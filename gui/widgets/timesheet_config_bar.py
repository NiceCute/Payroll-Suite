"""Thanh chọn file lương ``B_CC+OT``, kỳ ``C3``/``C2``, Quản lý Ngày lễ & Thiết lập chấm công của Tab 2."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from gui.i18n import i18n, t, t_button
from workflows.timesheet_workflow import BccotOptions, OtMode


class TimesheetConfigBar(QFrame):
    """Thẻ đầu trang gọn của Tab 2 — chọn file, kỳ tháng/năm và mở 2 hộp thoại cấu hình riêng."""

    file_changed = Signal(object)  # Path
    period_changed = Signal(int, int)  # (year, month)
    holidays_requested = Signal()
    options_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ConfigCard")
        self._file_path: Path | None = None
        self._options = BccotOptions()
        self._updating = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.file_label = QLabel(self)
        self.file_edit = QLineEdit(self)
        self.file_edit.setReadOnly(True)
        self.browse_btn = QPushButton(self)
        self.browse_btn.clicked.connect(self._browse)

        self.period_label = QLabel(self)
        self.month_spin, self.year_spin = QSpinBox(self), QSpinBox(self)
        self.month_spin.setRange(1, 12)
        self.month_spin.setValue(date.today().month)
        self.year_spin.setRange(2000, 2100)
        self.year_spin.setValue(date.today().year)
        self.month_spin.valueChanged.connect(self._emit_period)
        self.year_spin.valueChanged.connect(self._emit_period)

        self.holidays_btn = QPushButton(self)
        self.holidays_btn.clicked.connect(self.holidays_requested.emit)
        self.options_btn = QPushButton(self)
        self.options_btn.clicked.connect(self.options_requested.emit)

        for w in (self.file_label, self.file_edit, self.browse_btn, self.period_label,
                  self.month_spin, QLabel("/", self), self.year_spin, self.holidays_btn, self.options_btn):
            row.addWidget(w, 1 if w is self.file_edit else 0)
        outer.addLayout(row)

        self.options_summary_label = QLabel(self)
        self.options_summary_label.setProperty("role", "hint")
        outer.addWidget(self.options_summary_label)

        self.retranslate_ui()
        i18n.language_changed.connect(self.retranslate_ui)

    def file_path(self) -> Path | None:
        return self._file_path

    def period(self) -> tuple[int, int]:
        return self.year_spin.value(), self.month_spin.value()

    def set_file_path(self, path: Path) -> None:
        self._file_path = Path(path)
        self.file_edit.setText(self._file_path.name)
        self.file_edit.setToolTip(str(self._file_path))

    def set_period(self, year: int, month: int) -> None:
        self._updating = True
        try:
            self.month_spin.setValue(month)
            self.year_spin.setValue(year)
        finally:
            self._updating = False

    def set_options_summary(self, options: BccotOptions) -> None:
        self._options = options
        ot = t("timesheet_ui.opt.ot_auto_short" if options.ot_mode is OtMode.AUTO_DISTRIBUTE
               else "timesheet_ui.opt.ot_blank_short")
        self.options_summary_label.setText(t(
            "timesheet_ui.opt.summary",
            ot=ot,
            c2=options.ca2_daily_cap, c3=options.ca3_daily_cap, c4=options.ca4_daily_cap,
        ))

    def set_busy(self, busy: bool) -> None:
        for w in (self.browse_btn, self.month_spin, self.year_spin, self.holidays_btn, self.options_btn):
            w.setEnabled(not busy)

    def _browse(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, t("timesheet_ui.pick_file_title"), "", t("common.excel_filter"))
        if chosen:
            self.set_file_path(Path(chosen))
            self.file_changed.emit(self._file_path)

    def _emit_period(self, _value: int) -> None:
        if not self._updating:
            self.period_changed.emit(self.year_spin.value(), self.month_spin.value())

    def retranslate_ui(self) -> None:
        self.file_label.setText(t("timesheet_ui.label.file"))
        self.file_edit.setPlaceholderText(t("timesheet_ui.placeholder.file"))
        self.browse_btn.setText(t_button("bank.btn.browse"))
        self.period_label.setText(t("timesheet_ui.label.period"))
        self.holidays_btn.setText(t_button("timesheet_ui.btn.holidays"))
        self.options_btn.setText(t_button("timesheet_ui.btn.options"))
        self.set_options_summary(self._options)
