"""Hộp thoại Đồng bộ danh sách nhân sự từ Excel — quy trình an toàn 2 bước (Xem trước → Xác nhận lưu)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from gui.formatting import TablePreferences
from gui.i18n import i18n, t, t_button
from gui.theme import BASE_POINT_SIZE
from gui.views.master_view_helpers import (
    SYNC_CHANGE_COLUMNS,
    SYNC_ISSUE_COLUMNS,
    SYNC_KPI_SPECS,
    build_sync_change_rows,
    build_sync_issue_rows,
    confirm_directory_action,
    make_file_picker_row,
    sync_banner_state,
    update_sync_kpi,
)
from gui.widgets.accounting_table import AccountingTable
from gui.widgets.kpi_strip import KpiStrip
from gui.widgets.wheel_guard import guard_wheel_tree
from gui.workers import TaskRunner
from workflows.master_workflow import (
    MasterImportPreview,
    UpsertSummary,
    commit_sync_preview,
    list_excel_sheet_names,
    preview_sync_employee_list,
    preview_sync_payroll_pair,
    suggest_sync_sheet,
)

LABEL_BASE_WIDTH = 195
LABEL_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
MODE_EMPLOYEE_LIST = "employee_list"
MODE_PAYROLL_PAIR = "payroll_pair"


class MasterSyncDialog(QDialog):
    """Đồng bộ nhân sự từ sheet Danh sách CNV hoặc cặp Bảng lương + File ngân hàng."""

    def __init__(
        self,
        host: Any,
        *,
        db_path: Path | None = None,
        backup_dir: Path | None = None,
        preferences: TablePreferences | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._host = host
        self._db_path, self._backup_dir = db_path, backup_dir
        self._preferences = preferences or TablePreferences()
        self._mode = MODE_EMPLOYEE_LIST
        self._preview: MasterImportPreview | None = None
        self._summary: UpsertSummary | None = None
        self._labels: list[tuple[QLabel, str]] = []
        self._form_labels: list[QLabel] = []
        self._runner = TaskRunner(host, self)
        self._runner.running_changed.connect(self._on_running_changed)

        self.setMinimumSize(860, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        self.subtitle_label = QLabel(self)
        self.subtitle_label.setProperty("role", "hint")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)
        layout.addWidget(self._build_source_card())

        self.kpi_strip = KpiStrip(SYNC_KPI_SPECS, self)
        layout.addWidget(self.kpi_strip)

        self.banner = QFrame(self)
        self.banner.setObjectName("WarnBanner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(10, 6, 10, 6)
        self.banner_label = QLabel(self.banner)
        self.banner_label.setWordWrap(True)
        bl.addWidget(self.banner_label, 1)
        self.banner.hide()
        layout.addWidget(self.banner)

        self.tabs = QTabWidget(self)
        self.changes_table = AccountingTable(self, identity_columns=3)
        self.changes_table.apply_preferences(self._preferences)
        self.issues_table = AccountingTable(self, identity_columns=2)
        self.issues_table.apply_preferences(self._preferences)
        self.tabs.addTab(self.changes_table, "")
        self.tabs.addTab(self.issues_table, "")
        layout.addWidget(self.tabs, 1)

        btn_row = QHBoxLayout()
        self.preview_btn = QPushButton(self)
        self.preview_btn.setAutoDefault(False)
        self.preview_btn.clicked.connect(self.run_preview)
        self.cancel_btn = QPushButton(self)
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)
        self.commit_btn = QPushButton(self)
        self.commit_btn.setProperty("primary", True)
        self.commit_btn.setAutoDefault(False)
        self.commit_btn.setEnabled(False)
        self.commit_btn.clicked.connect(self.run_commit)
        btn_row.addWidget(self.preview_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.commit_btn)
        layout.addLayout(btn_row)

        self.retranslate_ui()
        self._render_empty_preview()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    # ------------------------------------------------------------------ build
    def _build_source_card(self) -> QFrame:
        card = QFrame(self)
        card.setObjectName("ConfigCard")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(14, 10, 14, 10)
        outer.setSpacing(10)

        mode_frame = QFrame(card)
        mode_frame.setObjectName("ModeSwitch")
        mr = QHBoxLayout(mode_frame)
        mr.setContentsMargins(2, 2, 2, 2)
        mr.setSpacing(2)
        self._mode_group = QButtonGroup(self)
        self.mode_list_btn, self.mode_pair_btn = QToolButton(mode_frame), QToolButton(mode_frame)
        for btn, mode, checked in (
            (self.mode_list_btn, MODE_EMPLOYEE_LIST, True),
            (self.mode_pair_btn, MODE_PAYROLL_PAIR, False),
        ):
            btn.setCheckable(True)
            btn.setChecked(checked)
            btn.clicked.connect(lambda _c=False, m=mode: self._set_mode(m))
            self._mode_group.addButton(btn)
            mr.addWidget(btn)
        mode_row = QHBoxLayout()
        mode_row.addWidget(mode_frame)
        mode_row.addStretch(1)
        outer.addLayout(mode_row)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(LABEL_ALIGN)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        src_box, self.source_edit, self.source_browse_btn, _ = make_file_picker_row(card, self._pick_source_file)
        self.sheet_combo = QComboBox(card)
        self.sheet_combo.currentIndexChanged.connect(lambda _i: self._invalidate_preview())
        acb_box, self.acb_edit, self.acb_browse_btn, self.acb_clear_btn = make_file_picker_row(
            card, lambda: self._pick_bank_file(self.acb_edit), self._invalidate_preview,
        )
        non_box, self.non_acb_edit, self.non_acb_browse_btn, self.non_acb_clear_btn = make_file_picker_row(
            card, lambda: self._pick_bank_file(self.non_acb_edit), self._invalidate_preview,
        )
        self._add_row(form, "directory.sync.source_file", src_box)
        self._add_row(form, "directory.sync.source_sheet", self.sheet_combo)
        self._add_row(form, "directory.sync.acb_file", acb_box)
        self._add_row(form, "directory.sync.non_acb_file", non_box)
        outer.addLayout(form)
        return card

    def _add_row(self, form: QFormLayout, key: str, field: QWidget | None) -> None:
        assert field is not None
        lbl = QLabel(self)
        lbl.setAlignment(LABEL_ALIGN)
        self._form_labels.append(lbl)
        self._labels.append((lbl, key))
        form.addRow(lbl, field)

    # --------------------------------------------------------------- actions
    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._reload_sheet_options()
        self._invalidate_preview()

    def _pick_source_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(self, t("directory.sync.pick_source"), "", t("common.excel_filter"))
        if selected:
            self.set_source_file(Path(selected))

    def set_source_file(self, path: Path) -> None:
        self.source_edit.setText(str(path))
        self._reload_sheet_options()
        self._invalidate_preview()

    def _pick_bank_file(self, target_edit: QLineEdit) -> None:
        selected, _ = QFileDialog.getOpenFileName(self, t("directory.sync.pick_bank"), "", t("common.excel_filter"))
        if selected:
            target_edit.setText(selected)
            self._invalidate_preview()

    def _reload_sheet_options(self) -> None:
        self.sheet_combo.blockSignals(True)
        try:
            self.sheet_combo.clear()
            if self._mode == MODE_EMPLOYEE_LIST:
                self.sheet_combo.addItem(t("directory.sync.sheet_auto"), "")
            raw = self.source_edit.text().strip()
            if not raw or not Path(raw).is_file():
                return
            path = Path(raw)
            for name in list_excel_sheet_names(path):
                self.sheet_combo.addItem(name, name)
            suggested = suggest_sync_sheet(path, self._mode)
            if suggested and (idx := self.sheet_combo.findData(suggested)) >= 0:
                self.sheet_combo.setCurrentIndex(idx)
        except Exception:  # noqa: BLE001
            return
        finally:
            self.sheet_combo.blockSignals(False)

    def _invalidate_preview(self) -> None:
        self._preview = None
        self._render_empty_preview()

    def _render_empty_preview(self) -> None:
        update_sync_kpi(self.kpi_strip, None)
        self.changes_table.set_data(SYNC_CHANGE_COLUMNS, [])
        self.issues_table.set_data(SYNC_ISSUE_COLUMNS, [])
        self.banner.hide()
        self.commit_btn.setEnabled(False)

    def _store_kwargs(self) -> dict[str, Any]:
        return {k: v for k, v in (("db_path", self._db_path), ("backup_dir", self._backup_dir)) if v is not None}

    def run_preview(self) -> None:
        source_raw = self.source_edit.text().strip()
        if not source_raw:
            self._show_banner(t("directory.sync.err_no_source"))
            return
        sheet = str(self.sheet_combo.currentData() or "")
        if self._mode == MODE_PAYROLL_PAIR and not sheet:
            self._show_banner(t("directory.sync.err_no_sheet"))
            return
        kwargs = {
            **self._store_kwargs(),
            "acb_path": Path(self.acb_edit.text().strip()) if self.acb_edit.text().strip() else None,
            "non_acb_path": Path(self.non_acb_edit.text().strip()) if self.non_acb_edit.text().strip() else None,
        }
        fn = preview_sync_employee_list if self._mode == MODE_EMPLOYEE_LIST else preview_sync_payroll_pair
        args: tuple[Any, ...] = (Path(source_raw), (sheet or None) if self._mode == MODE_EMPLOYEE_LIST else sheet)
        self._runner.start(
            fn, args=args, kwargs=kwargs, use_com=False,
            initial_status=t("directory.sync.progress_preview"), on_success=self.load_preview,
        )

    def load_preview(self, preview: MasterImportPreview) -> None:
        self._preview = preview
        blocked = update_sync_kpi(self.kpi_strip, preview)
        self.changes_table.set_data(SYNC_CHANGE_COLUMNS, build_sync_change_rows(preview, self._preferences.vni_preview))
        self.issues_table.set_data(SYNC_ISSUE_COLUMNS, build_sync_issue_rows(preview))
        banner_msg, tab_idx = sync_banner_state(preview)
        self._show_banner(banner_msg)
        if tab_idx is not None:
            self.tabs.setCurrentIndex(tab_idx)
        self.commit_btn.setEnabled(blocked == 0 and bool(preview.to_write))

    def run_commit(self) -> None:
        if self._preview is None or not self._preview.can_commit()[0] or not self._preview.to_write:
            return
        getter = getattr(self._host, "setting_value", None)
        need_confirm = bool(getter("accounting.confirm_before_execute", True)) if callable(getter) else True
        if need_confirm and not confirm_directory_action(
            self,
            t("directory.sync.confirm_title"),
            t("directory.sync.confirm_text", added=len(self._preview.new_ids),
              updated=len(self._preview.changed_ids), unchanged=len(self._preview.unchanged_ids)),
            t_button("directory.sync.btn_commit"),
        ):
            return
        self._runner.start(
            commit_sync_preview, args=(self._preview,), kwargs=self._store_kwargs(), use_com=False,
            initial_status=t("directory.sync.progress_commit"), on_success=self._on_commit_done,
        )

    def _on_commit_done(self, summary: UpsertSummary) -> None:
        self._summary = summary
        self.accept()

    def _on_running_changed(self, running: bool) -> None:
        self.preview_btn.setEnabled(not running)
        self.commit_btn.setEnabled(
            not running and self._preview is not None and self._preview.can_commit()[0] and bool(self._preview.to_write),
        )

    def _show_banner(self, message: str) -> None:
        self.banner_label.setText(message)
        self.banner.show()

    def commit_summary(self) -> UpsertSummary | None:
        return self._summary

    def label_column_width(self) -> int:
        return self._form_labels[0].width() if self._form_labels else 0

    def _sync_label_width(self) -> None:
        scale = max(0.5, self.font().pointSizeF() / BASE_POINT_SIZE) if self.font().pointSizeF() > 0 else 1.0
        metrics = QFontMetrics(self.font())
        width = max(int(LABEL_BASE_WIDTH * scale), max((metrics.horizontalAdvance(lbl.text()) for lbl in self._form_labels), default=0) + 8)
        for lbl in self._form_labels:
            lbl.setFixedWidth(width)

    def retranslate_ui(self, *_args: object) -> None:
        self.setWindowTitle(t("directory.sync.title"))
        self.subtitle_label.setText(t("directory.sync.subtitle"))
        self.mode_list_btn.setText(t_button("directory.sync.mode_employee_list"))
        self.mode_pair_btn.setText(t_button("directory.sync.mode_payroll_pair"))
        for lbl, key in self._labels:
            lbl.setText(t(key))
        self.source_edit.setPlaceholderText(t("directory.sync.ph_source"))
        self.acb_edit.setPlaceholderText(t("directory.sync.ph_bank"))
        self.non_acb_edit.setPlaceholderText(t("directory.sync.ph_bank"))
        for btn in (self.source_browse_btn, self.acb_browse_btn, self.non_acb_browse_btn):
            btn.setText(t_button("directory.sync.btn_browse"))
        for btn in (self.acb_clear_btn, self.non_acb_clear_btn):
            if btn is not None:
                btn.setText(t_button("directory.sync.btn_clear"))
        if self._mode == MODE_EMPLOYEE_LIST and self.sheet_combo.count() > 0 and self.sheet_combo.itemData(0) == "":
            self.sheet_combo.setItemText(0, t("directory.sync.sheet_auto"))
        self.tabs.setTabText(0, t_button("directory.sync.tab_changes"))
        self.tabs.setTabText(1, t_button("directory.sync.tab_issues"))
        self.preview_btn.setText(t_button("directory.sync.btn_preview"))
        self.commit_btn.setText(t_button("directory.sync.btn_commit"))
        self.cancel_btn.setText(t_button("common.cancel"))
        self._sync_label_width()
        if self._preview is not None:
            self.load_preview(self._preview)
