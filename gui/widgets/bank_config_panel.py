"""Khu cấu hình riêng của Tab 1 (Chi hộ lương): chế độ, file nguồn, 1..n file NH đích, đồng bộ A1/Nội dung.

Hỗ trợ thu gọn thành 1 dòng tóm tắt sau khi Phân tích để nhường tối đa diện tích cho bảng Preview & Ngoại lệ.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from gui.dialogs.mapping_dialog import MappingTargetSpec
from gui.i18n import i18n, t, t_button
from gui.icons import glyph_icon
from gui.theme import active_palette
from gui.widgets.bank_file_list import BankFileListWidget
from workflows.bank_mapping import KIND_SOURCE
from workflows.bank_workflow import (
    AnalyzeRequest,
    BankType,
    DisbursementMode,
    TextSyncOptions,
    suggest_source_sheets,
)


class BankConfigPanel(QFrame):
    """Thẻ cấu hình file nguồn/đích thu gọn được của Tab 1."""

    config_changed = Signal()
    mapping_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ConfigCard")
        self._mode = DisbursementMode.MONTHLY_SALARY
        self._source_path: Path | None = None
        self._source_sheet: str | None = None
        self._source_overrides: dict[str, int] = {}
        self._collapsed = False
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(8)
        root.addLayout(self._build_header())
        self.body = self._build_body()
        root.addWidget(self.body)
        self.retranslate_ui()
        self.refresh_icons(active_palette().text_muted)
        i18n.language_changed.connect(self.retranslate_ui)

    # ------------------------------------------------------------------ build
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        self.toggle_btn = QToolButton(self)
        self.toggle_btn.setObjectName("ConfigHeaderBtn")
        self.toggle_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle_btn.setIconSize(QSize(14, 14))
        self.toggle_btn.clicked.connect(lambda: self.set_collapsed(not self._collapsed))

        mode_box = QFrame(self)
        mode_box.setObjectName("ModeSwitch")
        mode_row = QHBoxLayout(mode_box)
        mode_row.setContentsMargins(2, 2, 2, 2)
        mode_row.setSpacing(2)
        self._mode_group = QButtonGroup(self)
        self.salary_btn, self.advance_btn = QToolButton(mode_box), QToolButton(mode_box)
        for btn, mode in ((self.salary_btn, DisbursementMode.MONTHLY_SALARY),
                          (self.advance_btn, DisbursementMode.SALARY_ADVANCE)):
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, m=mode: self.set_mode(m))
            self._mode_group.addButton(btn)
            mode_row.addWidget(btn)
        self.salary_btn.setChecked(True)

        self.mapping_btn = QPushButton(self)
        self.mapping_btn.setEnabled(False)
        self.mapping_btn.clicked.connect(self.mapping_requested.emit)
        row.addWidget(self.toggle_btn)
        row.addStretch(1)
        row.addWidget(mode_box)
        row.addWidget(self.mapping_btn)
        return row

    def _build_body(self) -> QWidget:
        body = QWidget(self)
        grid = QGridLayout(body)
        grid.setContentsMargins(2, 4, 2, 2)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 3)

        self.source_label = QLabel(body)
        self.source_edit = QLineEdit(body)
        self.source_edit.setReadOnly(True)
        self.source_browse_btn = QPushButton(body)
        self.source_browse_btn.clicked.connect(self._browse_source)
        self.sheet_combo = QComboBox(body)
        self.sheet_combo.setMinimumWidth(160)
        self.sheet_combo.currentIndexChanged.connect(self._on_source_sheet_changed)

        period_wrap = QWidget(body)
        pr = QHBoxLayout(period_wrap)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.setSpacing(6)
        self.auto_period_check = QCheckBox(period_wrap)
        self.auto_period_check.setChecked(True)
        self.auto_period_check.toggled.connect(self._on_auto_period_toggled)
        self.month_spin, self.year_spin = QSpinBox(period_wrap), QSpinBox(period_wrap)
        self.month_spin.setRange(1, 12)
        self.month_spin.setValue(date.today().month)
        self.year_spin.setRange(2000, 2100)
        self.year_spin.setValue(date.today().year)
        self.month_spin.valueChanged.connect(lambda _v: self.config_changed.emit())
        self.year_spin.valueChanged.connect(lambda _v: self.config_changed.emit())
        for w in (self.auto_period_check, self.month_spin, QLabel("/", period_wrap), self.year_spin):
            pr.addWidget(w)
        self._sync_period_enabled(True)

        src_row = QHBoxLayout()
        src_row.setSpacing(6)
        src_row.addWidget(self.source_edit, 1)
        src_row.addWidget(self.source_browse_btn)
        src_row.addWidget(self.sheet_combo)
        src_row.addWidget(period_wrap)
        grid.addWidget(self.source_label, 0, 0)
        grid.addLayout(src_row, 0, 1)

        self.banks_label = QLabel(body)
        self.bank_list = BankFileListWidget(body)
        self.bank_list.changed.connect(self._on_banks_changed)
        grid.addWidget(self.banks_label, 1, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.bank_list, 1, 1)

        self.sync_label = QLabel(body)
        sync_row = QHBoxLayout()
        sync_row.setSpacing(10)
        self.sync_title_check, self.sync_title_edit = QCheckBox(body), QLineEdit(body)
        self.sync_title_edit.setEnabled(False)
        self.sync_title_check.toggled.connect(self._on_sync_title_toggled)
        self.sync_title_edit.textChanged.connect(lambda _s: self.config_changed.emit())
        self.sync_desc_check, self.sync_desc_edit = QCheckBox(body), QLineEdit(body)
        self.sync_desc_edit.setEnabled(False)
        self.sync_desc_check.toggled.connect(self._on_sync_desc_toggled)
        self.sync_desc_edit.textChanged.connect(lambda _s: self.config_changed.emit())
        sync_row.addWidget(self.sync_title_check)
        sync_row.addWidget(self.sync_title_edit, 1)
        sync_row.addWidget(self.sync_desc_check)
        sync_row.addWidget(self.sync_desc_edit, 1)
        grid.addWidget(self.sync_label, 2, 0)
        grid.addLayout(sync_row, 2, 1)
        return body

    # -------------------------------------------------------------------- API
    def mode(self) -> DisbursementMode:
        return self._mode

    def set_mode(self, mode: DisbursementMode) -> None:
        if mode is self._mode:
            return
        self._mode = mode
        self.salary_btn.setChecked(mode is DisbursementMode.MONTHLY_SALARY)
        self.advance_btn.setChecked(mode is DisbursementMode.SALARY_ADVANCE)
        if self._source_path is not None:
            self._populate_source_sheets(self._source_path)
        self._update_header_summary()
        self.config_changed.emit()

    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self.body.setVisible(not self._collapsed)
        self.refresh_icons(active_palette().text_muted)
        self._update_header_summary()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for w in (self.salary_btn, self.advance_btn, self.source_browse_btn, self.sheet_combo,
                  self.sync_title_check, self.sync_desc_check, self.auto_period_check):
            w.setEnabled(not busy)
        self.bank_list.set_busy(busy)
        self.mapping_btn.setEnabled((not busy) and self.has_any_file())
        if not busy:
            self._sync_period_enabled(self.auto_period_check.isChecked())
            self.sync_title_edit.setEnabled(self.sync_title_check.isChecked())
            self.sync_desc_edit.setEnabled(self.sync_desc_check.isChecked())

    def has_any_file(self) -> bool:
        return self._source_path is not None or self.bank_list.count() > 0

    def is_ready_to_analyze(self) -> bool:
        return self._source_path is not None and self.bank_list.count() > 0

    def set_source_file(self, path: Path) -> None:
        self._source_path = Path(path)
        self._source_sheet = None
        self._source_overrides.clear()
        self.source_edit.setText(self._source_path.name)
        self.source_edit.setToolTip(str(self._source_path))
        self._populate_source_sheets(self._source_path)
        self._sync_buttons()
        self.config_changed.emit()

    def add_bank_file(self, path: Path, bank_type: BankType | None = None) -> None:
        self.bank_list.add_file(path, bank_type)

    def build_analyze_request(self) -> AnalyzeRequest:
        assert self._source_path is not None and self.bank_list.count() > 0
        period = None if self.auto_period_check.isChecked() else (self.month_spin.value(), self.year_spin.value())
        options = TextSyncOptions(
            update_title=self.sync_title_check.isChecked(),
            title_text=self.sync_title_edit.text().strip(),
            update_description=self.sync_desc_check.isChecked(),
            description_text=self.sync_desc_edit.text().strip(),
        )
        return AnalyzeRequest(
            source_path=self._source_path, mode=self._mode, bank_files=self.bank_list.bank_inputs(),
            period=period, source_sheet=self._source_sheet,
            source_overrides=dict(self._source_overrides) or None, options=options,
        )

    def mapping_targets(self) -> list[MappingTargetSpec]:
        targets: list[MappingTargetSpec] = []
        if self._source_path is not None:
            targets.append(MappingTargetSpec(
                "source", t("mapping.target_source", name=self._source_path.name), self._source_path,
                KIND_SOURCE, mode=self._mode, sheet_name=self._source_sheet, overrides=dict(self._source_overrides),
            ))
        targets.extend(self.bank_list.mapping_targets())
        return targets

    def apply_mapping_results(self, mappings: dict[str, tuple[str | None, dict[str, int]]]) -> None:
        if "source" in mappings:
            sheet, ovr = mappings["source"]
            self._source_sheet, self._source_overrides = sheet, dict(ovr)
            if (idx := self.sheet_combo.findData(sheet)) >= 0:
                self.sheet_combo.setCurrentIndex(idx)
        self.bank_list.apply_mappings(mappings)
        self.config_changed.emit()

    # --------------------------------------------------------------- internal
    def _browse_source(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, t("bank.pick_source_title"), "", t("common.excel_filter"))
        if chosen:
            self.set_source_file(Path(chosen))

    def _populate_source_sheets(self, path: Path) -> None:
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItem(t("bank.sheet_auto"), None)
        try:
            for cand in suggest_source_sheets(path, self._mode):
                self.sheet_combo.addItem(t("mapping.sheet_option", name=cand.sheet_name, score=round(cand.score)),
                                         cand.sheet_name)
        except Exception:  # noqa: BLE001
            pass
        idx = self.sheet_combo.findData(self._source_sheet) if self._source_sheet else 0
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)

    def _on_source_sheet_changed(self, _index: int) -> None:
        self._source_sheet = self.sheet_combo.currentData()
        self.config_changed.emit()

    def _on_auto_period_toggled(self, auto: bool) -> None:
        self._sync_period_enabled(auto)
        self.config_changed.emit()

    def _on_sync_title_toggled(self, checked: bool) -> None:
        self.sync_title_edit.setEnabled(checked)
        self.config_changed.emit()

    def _on_sync_desc_toggled(self, checked: bool) -> None:
        self.sync_desc_edit.setEnabled(checked)
        self.config_changed.emit()

    def _on_banks_changed(self) -> None:
        self._sync_buttons()
        self.config_changed.emit()

    def _sync_period_enabled(self, auto: bool) -> None:
        enabled = (not auto) and (not self._busy)
        self.month_spin.setEnabled(enabled)
        self.year_spin.setEnabled(enabled)

    def _sync_buttons(self) -> None:
        self.mapping_btn.setEnabled((not self._busy) and self.has_any_file())
        self._update_header_summary()

    def _update_header_summary(self) -> None:
        mode_text = t(f"report.mode.{self._mode.value}")
        src_text = self._source_path.name if self._source_path else t("bank.no_source")
        self.toggle_btn.setText(t_button("bank.config_summary", mode=mode_text, source=src_text, count=self.bank_list.count()))

    def refresh_icons(self, color: str) -> None:
        self.toggle_btn.setIcon(glyph_icon("chevron_right" if self._collapsed else "chevron_down", color, 14))

    def retranslate_ui(self) -> None:
        self.salary_btn.setText(t_button("report.mode.MONTHLY_SALARY"))
        self.advance_btn.setText(t_button("report.mode.SALARY_ADVANCE"))
        self.mapping_btn.setText(t_button("bank.btn.mapping"))
        self.source_label.setText(t("bank.label.source"))
        self.source_edit.setPlaceholderText(t("bank.placeholder.source"))
        self.source_browse_btn.setText(t_button("bank.btn.browse"))
        self.auto_period_check.setText(t_button("bank.auto_period"))
        self.banks_label.setText(t("bank.label.banks"))
        self.sync_label.setText(t("bank.label.sync"))
        self.sync_title_check.setText(t_button("bank.sync_title"))
        self.sync_title_edit.setPlaceholderText(t("bank.sync_title_placeholder"))
        self.sync_desc_check.setText(t_button("bank.sync_desc"))
        self.sync_desc_edit.setPlaceholderText(t("bank.sync_desc_placeholder"))
        if self.sheet_combo.count() > 0:
            self.sheet_combo.setItemText(0, t("bank.sheet_auto"))
        self.bank_list.retranslate_ui()
        self._update_header_summary()
