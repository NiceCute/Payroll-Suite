"""Tab 3 — Danh sách nhân sự gốc & Lịch sử thay đổi.

- Dải thẻ KPI gọn (Tổng nhân sự · Đang hoạt động · Đã ẩn · Chưa có số TK).
- 2 tab con: Danh sách nhân sự (tìm kiếm, lọc, Thêm/Sửa/Ẩn-Hiện, Đồng bộ Excel 2 bước)
  và Lịch sử thay đổi (ngôn ngữ đời thường, không lộ tên bảng/cột cơ sở dữ liệu).
- Tuân thủ 100% ``vni_preview`` & ``MainWindow.preferences_changed``; chỉ gọi tầng ``workflows/``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from gui.dialogs.employee_edit_dialog import EmployeeEditDialog
from gui.dialogs.master_sync_dialog import MasterSyncDialog
from gui.formatting import TablePreferences
from gui.i18n import i18n, t, t_button
from gui.theme import active_palette
from gui.views.master_view_helpers import (
    DIRECTORY_COLUMNS,
    DIRECTORY_KPI_SPECS,
    HISTORY_COLUMNS,
    STATUS_FILTERS,
    build_directory_rows,
    build_history_rows,
    confirm_directory_action,
    update_directory_kpi,
)
from gui.widgets.accounting_table import AccountingTable
from gui.widgets.kpi_strip import KpiStrip
from workflows.master_workflow import (
    DirectorySummary,
    HistoryRecord,
    filter_directory_employees,
    list_change_history,
    list_directory_employees,
    set_directory_employee_active,
)


class MasterDataView(QWidget):
    """Màn hình nghiệp vụ Tab 3 — Danh sách nhân sự gốc."""

    data_changed = Signal()

    def __init__(
        self,
        host: Any,
        *,
        db_path: Path | None = None,
        backup_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._host = host
        self._db_path, self._backup_dir = db_path, backup_dir
        self._employees: list[Any] = []
        self._filtered: list[Any] = []
        self._summary = DirectorySummary(0, 0, 0, 0)
        self._history: list[HistoryRecord] = []
        self._status_filter = "ALL"
        self._busy = False
        self._preferences: TablePreferences = (
            host.table_preferences() if hasattr(host, "table_preferences") else TablePreferences()
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 0)
        layout.setSpacing(8)
        self.kpi_strip = KpiStrip(DIRECTORY_KPI_SPECS, self)
        layout.addWidget(self.kpi_strip)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_directory_tab(), "")
        self.tabs.addTab(self._build_history_tab(), "")
        self.tabs.currentChanged.connect(self._on_subtab_changed)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self._build_footer())

        if hasattr(host, "preferences_changed"):
            host.preferences_changed.connect(self.apply_preferences)
        if hasattr(host, "busy_changed"):
            host.busy_changed.connect(self._on_host_busy_changed)
        i18n.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()
        self.reload_data()

    # ------------------------------------------------------------------ build
    def _build_directory_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(8)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        self.search_edit = QLineEdit(page)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(160)
        self.search_edit.textChanged.connect(self._render_directory_table)
        toolbar.addWidget(self.search_edit, 1)

        bar = QWidget(page)
        bar.setObjectName("FilterBar")
        brow = QHBoxLayout(bar)
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(4)
        self._filter_group = QButtonGroup(self)
        self.filter_buttons: dict[str, QToolButton] = {}
        for code, _key in STATUS_FILTERS:
            btn = QToolButton(bar)
            btn.setCheckable(True)
            btn.setChecked(code == "ALL")
            btn.clicked.connect(lambda _c=False, c=code: self._set_filter(c))
            self._filter_group.addButton(btn)
            self.filter_buttons[code] = btn
            brow.addWidget(btn)
        toolbar.addWidget(bar)

        self.add_btn, self.edit_btn = QPushButton(page), QPushButton(page)
        self.toggle_active_btn, self.sync_btn = QPushButton(page), QPushButton(page)
        self.add_btn.setProperty("primary", True)
        self.edit_btn.setEnabled(False)
        self.toggle_active_btn.setEnabled(False)
        self.add_btn.clicked.connect(self.open_add_dialog)
        self.edit_btn.clicked.connect(self.open_edit_dialog)
        self.toggle_active_btn.clicked.connect(self.toggle_selected_active)
        self.sync_btn.clicked.connect(self.open_sync_dialog)
        for btn in (self.add_btn, self.edit_btn, self.toggle_active_btn, self.sync_btn):
            toolbar.addWidget(btn)
        layout.addLayout(toolbar)

        self.table = AccountingTable(page, identity_columns=3)
        self.table.apply_preferences(self._preferences)
        self.table.selectionModel().selectionChanged.connect(self._sync_selection_buttons)
        self.table.doubleClicked.connect(lambda _idx: self.open_edit_dialog())
        layout.addWidget(self.table, 1)
        return page

    def _build_history_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.history_search = QLineEdit(page)
        self.history_search.setClearButtonEnabled(True)
        self.history_search.textChanged.connect(self._render_history_table)
        self.history_refresh_btn = QPushButton(page)
        self.history_refresh_btn.clicked.connect(self.reload_history)
        bar.addWidget(self.history_search, 1)
        bar.addWidget(self.history_refresh_btn)
        layout.addLayout(bar)
        self.history_table = AccountingTable(page, identity_columns=2)
        self.history_table.apply_preferences(self._preferences)
        layout.addWidget(self.history_table, 1)
        return page

    def _build_footer(self) -> QFrame:
        footer = QFrame(self)
        footer.setObjectName("ActionFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.footer_label = QLabel(footer)
        self.footer_label.setProperty("role", "muted")
        self.refresh_btn = QPushButton(footer)
        self.refresh_btn.clicked.connect(self.reload_data)
        row.addWidget(self.footer_label, 1)
        row.addWidget(self.refresh_btn)
        return footer

    # ------------------------------------------------------------------- data
    def _store_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if self._db_path is not None:
            kwargs["db_path"] = self._db_path
        if self._backup_dir is not None:
            kwargs["backup_dir"] = self._backup_dir
        return kwargs

    def reload_data(self) -> None:
        self._employees, self._summary = list_directory_employees(**self._store_kwargs())
        update_directory_kpi(self.kpi_strip, self._summary)
        self._render_directory_table()
        self.reload_history()

    def reload_history(self) -> None:
        self._history = list_change_history(**self._store_kwargs())
        self._render_history_table()

    def _set_filter(self, code: str) -> None:
        self._status_filter = code
        self._render_directory_table()

    def _render_directory_table(self) -> None:
        self._filtered = filter_directory_employees(
            self._employees, self.search_edit.text(), self._status_filter, self._preferences.vni_preview,
        )
        self.table.set_data(DIRECTORY_COLUMNS, build_directory_rows(self._filtered, self._preferences.vni_preview))
        self._sync_selection_buttons()
        self._update_footer_summary()

    def _render_history_table(self) -> None:
        self.history_table.set_data(HISTORY_COLUMNS, build_history_rows(self._history, self.history_search.text()))
        self._update_footer_summary()

    def _selected_employee(self) -> Any | None:
        index = self.table.currentIndex()
        row = index.row() if index.isValid() else -1
        return self._filtered[row] if 0 <= row < len(self._filtered) else None

    def _sync_selection_buttons(self, *_args: object) -> None:
        emp = self._selected_employee()
        idle = not self._busy
        self.add_btn.setEnabled(idle)
        self.sync_btn.setEnabled(idle)
        self.refresh_btn.setEnabled(idle)
        self.history_refresh_btn.setEnabled(idle)
        self.edit_btn.setEnabled(idle and emp is not None)
        self.toggle_active_btn.setEnabled(idle and emp is not None)
        self.toggle_active_btn.setText(t_button("directory.btn.hide" if (emp is None or emp.is_active) else "directory.btn.show"))

    def _on_subtab_changed(self, index: int) -> None:
        if index == 1:
            self.reload_history()
        self._update_footer_summary()

    def _update_footer_summary(self) -> None:
        if self.tabs.currentIndex() == 1:
            self.footer_label.setText(t("directory.footer.history_summary", shown=self.history_table.table_model.rowCount()))
        else:
            self.footer_label.setText(t("directory.footer.summary", shown=len(self._filtered), total=self._summary.total))

    # ---------------------------------------------------------------- actions
    def open_add_dialog(self) -> int:
        return int(QDialog.DialogCode.Rejected) if self._busy else self._run_edit_dialog(None)

    def open_edit_dialog(self) -> int:
        emp = self._selected_employee()
        return int(QDialog.DialogCode.Rejected) if (self._busy or emp is None) else self._run_edit_dialog(emp)

    def _run_edit_dialog(self, employee: Any | None) -> int:
        dialog = EmployeeEditDialog(employee, **self._store_kwargs(), parent=self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            action, saved = dialog.saved_result()
            self.reload_data()
            if action in ("INSERT", "UPDATE"):
                self.data_changed.emit()
            toast_map = {
                "INSERT": (t("directory.toast.added", employee_id=saved.employee_id), "success"),
                "UPDATE": (t("directory.toast.updated", employee_id=saved.employee_id), "success"),
            }
            msg, kind = toast_map.get(action, (t("directory.toast.unchanged"), "info"))
            self._call_host("show_toast", msg, kind)
        return result

    def toggle_selected_active(self) -> bool:
        emp = self._selected_employee()
        if self._busy or emp is None:
            return False
        target_active = not emp.is_active
        confirmed = confirm_directory_action(
            self,
            t("directory.confirm.show_title" if target_active else "directory.confirm.hide_title"),
            t("directory.confirm.show_text" if target_active else "directory.confirm.hide_text",
              name=emp.full_name_unicode or emp.employee_id, employee_id=emp.employee_id),
            t_button("directory.btn.show" if target_active else "directory.btn.hide"),
        )
        if not confirmed:
            return False
        set_directory_employee_active(emp.employee_id, target_active, **self._store_kwargs())
        self.reload_data()
        self.data_changed.emit()
        self._call_host("show_toast", t("directory.toast.shown" if target_active else "directory.toast.hidden", employee_id=emp.employee_id), "success")
        return True

    def open_sync_dialog(self) -> int:
        if self._busy:
            return int(QDialog.DialogCode.Rejected)
        dialog = MasterSyncDialog(self._host, **self._store_kwargs(), preferences=self._preferences, parent=self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            summary = dialog.commit_summary()
            self.reload_data()
            self.data_changed.emit()
            if summary is not None:
                self._call_host("show_toast", t("directory.sync.toast_saved", added=len(summary.inserted), updated=len(summary.updated)), "success")
        return result

    # -------------------------------------------------------------------- API
    def has_running_task(self) -> bool:
        return self._busy

    def _on_host_busy_changed(self, busy: bool) -> None:
        self._busy = busy
        self._sync_selection_buttons()

    def apply_preferences(self, prefs: TablePreferences) -> None:
        vni_changed = prefs.vni_preview != self._preferences.vni_preview
        self._preferences = prefs
        self.table.apply_preferences(prefs)
        self.history_table.apply_preferences(prefs)
        if vni_changed:
            self._render_directory_table()

    def refresh_icons(self, _color: str) -> None:
        muted = active_palette().text_disabled
        self.table.set_muted_color(muted)
        self.history_table.set_muted_color(muted)

    def _call_host(self, method: str, *args: Any) -> None:
        fn = getattr(self._host, method, None)
        if callable(fn):
            fn(*args)

    def retranslate_ui(self, *_args: object) -> None:
        self.tabs.setTabText(0, t_button("directory.tab.list"))
        self.tabs.setTabText(1, t_button("directory.tab.history"))
        self.search_edit.setPlaceholderText(t("directory.search_placeholder"))
        self.history_search.setPlaceholderText(t("directory.history.search_placeholder"))
        for code, key in STATUS_FILTERS:
            self.filter_buttons[code].setText(t_button(key))
        self.add_btn.setText(t_button("directory.btn.add"))
        self.edit_btn.setText(t_button("directory.btn.edit"))
        self.sync_btn.setText(t_button("directory.btn.sync"))
        self.history_refresh_btn.setText(t_button("directory.btn.refresh"))
        self.refresh_btn.setText(t_button("directory.btn.refresh"))
        self._sync_selection_buttons()
        self._render_directory_table()
        self._render_history_table()
