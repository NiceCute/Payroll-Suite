"""Tab 1 — Chi hộ lương (Lương tháng & Tạm ứng → ACB / Ngoài ACB, ``WritePolicy.NEW_FILE``).

- Khu cấu hình nguồn/đích gọn gàng (tự thu gọn sau khi Phân tích) + hộp thoại Ghép cột 3 tầng.
- Dải thẻ KPI thanh lịch + Bảng Preview ``AccountingTable`` hỗ trợ ``vni_preview`` & cảnh báo "số tiền cũ".
- Ngăn ``ExceptionDrawer`` nối trực tiếp ``bank_workflow`` (luật X5 bất khả xâm phạm + ghi chú nhắc "Đặt 0").
- Tác vụ Phân tích & Xuất file chạy qua ``TaskRunner`` (``QThread`` an toàn Excel COM), khóa nút khi đang chạy.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from gui.dialogs.mapping_dialog import MappingDialog
from gui.formatting import TablePreferences
from gui.i18n import current_language, i18n, t, t_button
from gui.theme import active_palette
from gui.views.bank_view_helpers import (
    FILTERS,
    KPI_SPECS,
    PREVIEW_COLUMNS,
    analysis_status_text,
    build_preview_rows,
    build_ui_exceptions,
    confirm_bank_export,
    update_bank_kpi,
)
from gui.widgets.accounting_table import AccountingTable
from gui.widgets.bank_config_panel import BankConfigPanel
from gui.widgets.exception_drawer import ExceptionDrawer
from gui.widgets.exception_split import ExceptionSplitView
from gui.widgets.kpi_strip import KpiStrip
from gui.widgets.toast import open_folder
from gui.workers import TaskRunner
from workflows.bank_workflow import (
    BankAnalysis,
    DisbursementResult,
    analyze_with_defaults,
    bulk_resolve,
    check_can_execute,
    execute_with_defaults,
    reset_exception,
    resolve_exception,
)


class BankTransferView(QWidget):
    """Màn hình nghiệp vụ Tab 1 — Chi hộ lương."""

    def __init__(self, host: Any, parent: QWidget | None = None, mapping_store: Any = None) -> None:
        super().__init__(parent)
        self._host = host
        self._mapping_store = mapping_store
        self._analysis: BankAnalysis | None = None
        self._active_filter = "ALL"
        self._busy = False
        self._preferences: TablePreferences = (
            host.table_preferences() if hasattr(host, "table_preferences") else TablePreferences()
        )
        self._runner = TaskRunner(host, self)
        self._runner.running_changed.connect(self._on_running_changed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 0)
        layout.setSpacing(8)

        self.config_panel = BankConfigPanel(self)
        self.config_panel.config_changed.connect(self.invalidate_analysis)
        self.config_panel.mapping_requested.connect(self.open_mapping_dialog)
        layout.addWidget(self.config_panel)

        self.kpi_strip = KpiStrip(KPI_SPECS, self)
        layout.addWidget(self.kpi_strip)
        layout.addLayout(self._build_filter_bar())

        self.old_amount_banner = QFrame(self)
        self.old_amount_banner.setObjectName("WarnBanner")
        wb = QHBoxLayout(self.old_amount_banner)
        wb.setContentsMargins(10, 6, 10, 6)
        self.old_amount_label = QLabel(self.old_amount_banner)
        self.old_amount_label.setWordWrap(True)
        wb.addWidget(self.old_amount_label, 1)
        self.old_amount_banner.hide()
        layout.addWidget(self.old_amount_banner)

        self.table = AccountingTable(self, identity_columns=3)
        self.table.apply_preferences(self._preferences)
        self.drawer = ExceptionDrawer(self)
        self.drawer.resolution_changed.connect(self._on_resolution_changed)
        self.drawer.bulk_applied.connect(self._on_bulk_applied)
        self.split = ExceptionSplitView(self.table, self.drawer, self)
        layout.addWidget(self.split, 1)
        layout.addWidget(self._build_footer())

        if hasattr(host, "preferences_changed"):
            host.preferences_changed.connect(self.apply_preferences)
        i18n.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()
        self._refresh_view()

    # ------------------------------------------------------------------ build
    def _build_filter_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        bar = QWidget(self)
        bar.setObjectName("FilterBar")
        brow = QHBoxLayout(bar)
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(6)
        self._filter_group = QButtonGroup(self)
        self.filter_buttons: dict[str, QToolButton] = {}
        for code, _key in FILTERS:
            btn = QToolButton(bar)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, f=code: self._set_filter(f))
            self._filter_group.addButton(btn)
            self.filter_buttons[code] = btn
            brow.addWidget(btn)
        self.filter_buttons["ALL"].setChecked(True)
        row.addWidget(bar)
        row.addStretch(1)
        return row

    def _build_footer(self) -> QFrame:
        footer = QFrame(self)
        footer.setObjectName("ActionFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.gate_label = QLabel(footer)
        self.gate_label.setProperty("role", "muted")
        self.gate_label.setWordWrap(True)
        self.analyze_btn = QPushButton(footer)
        self.analyze_btn.clicked.connect(self.run_analyze)
        self.execute_btn = QPushButton(footer)
        self.execute_btn.setProperty("primary", True)
        self.execute_btn.setEnabled(False)
        self.execute_btn.clicked.connect(self.run_execute)
        row.addWidget(self.gate_label, 1)
        row.addWidget(self.analyze_btn)
        row.addWidget(self.execute_btn)
        return footer

    # -------------------------------------------------------------------- API
    def has_running_task(self) -> bool:
        return self._busy or self._runner.is_running()

    def analysis(self) -> BankAnalysis | None:
        return self._analysis

    def invalidate_analysis(self, *, reset_status: bool = True) -> None:
        """A-10: Hủy phiên phân tích cũ khi cấu hình nguồn/đích/kỳ/nhân sự thay đổi."""
        if self._analysis is None:
            self._sync_action_buttons()
            return
        self._analysis = None
        self.drawer.set_items([])
        self._refresh_view()
        if reset_status:
            self._call_host("set_ready")

    def apply_preferences(self, prefs: TablePreferences) -> None:
        self._preferences = prefs
        self.table.apply_preferences(prefs)
        if self._analysis is not None:
            self._refresh_table_and_kpi()

    def refresh_icons(self, color: str) -> None:
        self.config_panel.refresh_icons(color)
        self.drawer.refresh_icons(color)
        self.table.set_muted_color(active_palette().text_disabled)
        self.table.viewport().update()

    def load_analysis(self, analysis: BankAnalysis, *, collapse_config: bool = True) -> None:
        """Nạp kết quả phân tích vào giao diện (dùng sau Analyze và trong kiểm thử UI)."""
        self._analysis = analysis
        if collapse_config:
            self.config_panel.set_collapsed(True)
        self.drawer.set_items(build_ui_exceptions(self._analysis))
        self._refresh_view()
        self._sync_status_bar()

    def open_mapping_dialog(self) -> int:
        targets = self.config_panel.mapping_targets()
        if not targets:
            return int(QDialog.DialogCode.Rejected)
        dialog = MappingDialog(targets, self, store=self._mapping_store)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            self.config_panel.apply_mapping_results(dialog.result_mappings())
            self._call_host("show_toast", t("mapping.applied"), "info")
        return result

    # ------------------------------------------------------------ run workers
    def run_analyze(self) -> None:
        if self.has_running_task() or not self.config_panel.is_ready_to_analyze():
            return
        self._runner.start(
            analyze_with_defaults,
            args=(self.config_panel.build_analyze_request(),),
            use_com=False,
            initial_status=t("bank.progress.analyzing"),
            on_success=self._on_analyze_done,
        )

    def _on_analyze_done(self, analysis: BankAnalysis) -> None:
        self.load_analysis(analysis, collapse_config=True)
        self._call_host("show_toast", t("bank.toast.analyzed", rows=len(analysis.bank_session.lines)), "success")

    def run_execute(self) -> None:
        if self.has_running_task() or self._analysis is None:
            return
        gate = check_can_execute(self._analysis)
        if not gate.allowed:
            self._refresh_gate()
            self.drawer.set_collapsed(False)
            self._call_host("show_error", "\n".join(gate.messages(current_language())), t("worker.err.safety_guidance"))
            return
        if self._setting_bool("accounting.confirm_before_execute", True) and not confirm_bank_export(
            self, self._analysis, self._preferences,
        ):
            return
        analysis = self._analysis

        def _task(on_progress: Any) -> DisbursementResult:
            stage_map = {
                "backup": (25, t("bank.progress.backup")),
                "write": (60, t("bank.progress.write")),
                "verify": (88, t("bank.progress.verify")),
            }
            return execute_with_defaults(
                analysis, on_stage=lambda s: on_progress(*stage_map.get(s, (None, t("status.working")))),
            )

        self._runner.start(
            _task, use_com=True, pass_progress=True, indeterminate=False,
            initial_status=t("bank.progress.backup"), on_success=self._on_execute_done,
        )

    def _on_execute_done(self, result: DisbursementResult) -> None:
        self._call_host("set_status", t("bank.status.exported", files=len(result.outputs)))
        self._call_host(
            "show_toast",
            t("bank.toast.exported", files=len(result.outputs), report=result.report_path.name),
            "success",
        )
        self.invalidate_analysis(reset_status=False)
        if self._setting_bool("accounting.auto_open_output", False):
            open_folder(result.report_path.parent)

    # --------------------------------------------------------------- drawer
    def _on_resolution_changed(self, exception_id: str, action: str) -> None:
        if self._analysis is None:
            return
        try:
            resolve_exception(self._analysis, exception_id, action) if action else reset_exception(self._analysis, exception_id)
        except Exception as exc:  # noqa: BLE001
            self._call_host("show_error", str(exc), t("worker.err.safety_guidance"))
            self.drawer.set_items(build_ui_exceptions(self._analysis))
            return
        self._refresh_view()
        self._sync_status_bar()

    def _on_bulk_applied(self, code: str, action: str, _ids: list[str]) -> None:
        if self._analysis is None:
            return
        try:
            bulk_resolve(self._analysis, code, action, confirmed=True, only_unresolved=False)
        except Exception as exc:  # noqa: BLE001
            self._call_host("show_error", str(exc), t("worker.err.safety_guidance"))
        self.drawer.set_items(build_ui_exceptions(self._analysis))
        self._refresh_view()
        self._sync_status_bar()

    def _sync_status_bar(self) -> None:
        if self._analysis is not None:
            self._call_host("set_status", analysis_status_text(self._analysis))

    # --------------------------------------------------------------- refresh
    def _set_filter(self, code: str) -> None:
        self._active_filter = code
        self._refresh_table_and_kpi()

    def _refresh_view(self) -> None:
        self._refresh_table_and_kpi()
        self._refresh_gate()
        self._sync_action_buttons()

    def _refresh_table_and_kpi(self) -> None:
        if self._analysis is None:
            self.table.set_data(PREVIEW_COLUMNS, [])
            update_bank_kpi(self.kpi_strip, None, self._preferences)
            self.old_amount_banner.hide()
            return
        rows, old_warns, written, total = build_preview_rows(self._analysis, self._preferences, self._active_filter)
        self.table.set_data(PREVIEW_COLUMNS, rows)
        self.old_amount_banner.setVisible(old_warns > 0)
        if old_warns > 0:
            self.old_amount_label.setText(t("bank.warn.old_amount_banner", count=old_warns))
        update_bank_kpi(self.kpi_strip, self._analysis, self._preferences, written, total)

    def _refresh_gate(self) -> None:
        if self._analysis is None:
            self.gate_label.setText(t("bank.gate.no_analysis"))
            return
        gate = check_can_execute(self._analysis, check_file_locks=False)
        self.gate_label.setText(t("bank.gate.ready") if gate.allowed else " · ".join(gate.messages(current_language())[:2]))

    def _sync_action_buttons(self) -> None:
        busy = self.has_running_task()
        self.analyze_btn.setEnabled((not busy) and self.config_panel.is_ready_to_analyze())
        can_run = (
            (not busy) and self._analysis is not None
            and check_can_execute(self._analysis, check_file_locks=False).allowed
        )
        self.execute_btn.setEnabled(can_run)

    def _on_running_changed(self, running: bool) -> None:
        self._busy = running
        self.config_panel.set_busy(running)
        self.drawer.setEnabled(not running)
        self._sync_action_buttons()

    def _setting_bool(self, key: str, default: bool) -> bool:
        getter = getattr(self._host, "current_settings_values", None)
        values = getter() if callable(getter) else None
        return bool(values[key]) if isinstance(values, dict) and key in values else default

    def _call_host(self, method: str, *args: Any) -> None:
        if callable(func := getattr(self._host, method, None)):
            func(*args)

    def retranslate_ui(self) -> None:
        for code, key in FILTERS:
            self.filter_buttons[code].setText(t_button(key))
        self.analyze_btn.setText(t_button("bank.btn.analyze"))
        self.execute_btn.setText(t_button("bank.btn.export"))
        if self._analysis is not None:
            self.drawer.set_items(build_ui_exceptions(self._analysis))
            self._refresh_view()
            self._sync_status_bar()
        else:
            self._refresh_gate()
