"""Hộp thoại Thiết lập chấm công (Tab 2) — trục nhãn trái cố định thẳng dọc chuẩn M5.1."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from gui.i18n import i18n, t, t_button
from gui.theme import BASE_POINT_SIZE
from gui.widgets.wheel_guard import guard_wheel_tree
from workflows.timesheet_workflow import BccotOptions, OtMode

LABEL_BASE_WIDTH = 225
LABEL_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

OT_MODE_OPTIONS: tuple[tuple[OtMode, str], ...] = (
    (OtMode.AUTO_DISTRIBUTE, "timesheet_ui.opt.ot_auto"),
    (OtMode.LEAVE_BLANK, "timesheet_ui.opt.ot_blank"),
)


def _make_combo(parent: QWidget, options: Sequence[tuple[Any, str]]) -> QComboBox:
    combo = QComboBox(parent)
    for data, _key in options:
        combo.addItem("", data)
    return combo


def _translate_combo(combo: QComboBox, options: Sequence[tuple[Any, str]]) -> None:
    for idx, (_data, key) in enumerate(options):
        combo.setItemText(idx, t(key))


def _make_hour_spin(parent: QWidget) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setRange(0.5, 24.0)
    spin.setSingleStep(0.5)
    spin.setDecimals(1)
    return spin


class TimesheetOptionsDialog(QDialog):
    """Cấu hình chế độ tăng ca và trần giờ Ca 2 / Ca 3 / Ca 4 (giữ cố định quy tắc ngày công lẻ & ký hiệu X/N)."""

    def __init__(self, current: BccotOptions | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels: list[tuple[QLabel, str]] = []
        self._form_labels: list[QLabel] = []
        self._groups: list[tuple[QGroupBox, str]] = []

        self.setMinimumWidth(620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        rules_box, rules_form = self._group("timesheet_ui.opt.group_rules")
        self.ot_mode_combo = _make_combo(rules_box, OT_MODE_OPTIONS)
        self._row(rules_form, "timesheet_ui.opt.ot_mode", self.ot_mode_combo)
        self.fixed_rules_note = QLabel(rules_box)
        self.fixed_rules_note.setWordWrap(True)
        self.fixed_rules_note.setProperty("role", "hint")
        self._labels.append((self.fixed_rules_note, "timesheet_ui.opt.fixed_rules_note"))
        rules_form.addRow(self.fixed_rules_note)
        layout.addWidget(rules_box)

        caps_box, caps_form = self._group("timesheet_ui.opt.group_caps")
        self.ca2_spin = _make_hour_spin(caps_box)
        self.ca3_spin = _make_hour_spin(caps_box)
        self.ca4_spin = _make_hour_spin(caps_box)
        self._row(caps_form, "timesheet_ui.opt.cap_ca2", self.ca2_spin)
        self._row(caps_form, "timesheet_ui.opt.cap_ca3", self.ca3_spin)
        self._row(caps_form, "timesheet_ui.opt.cap_ca4", self.ca4_spin)
        layout.addWidget(caps_box)

        self.buttons = QDialogButtonBox(self)
        self.restore_btn = QPushButton(self)
        self.ok_btn = QPushButton(self)
        self.ok_btn.setProperty("primary", True)
        self.ok_btn.setDefault(True)
        self.cancel_btn = QPushButton(self)
        self.buttons.addButton(self.restore_btn, QDialogButtonBox.ButtonRole.ResetRole)
        self.buttons.addButton(self.ok_btn, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.addButton(self.cancel_btn, QDialogButtonBox.ButtonRole.RejectRole)
        self.restore_btn.clicked.connect(lambda: self.load_options(BccotOptions()))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.load_options(current or BccotOptions())
        self.retranslate_ui()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    def _group(self, title_key: str) -> tuple[QGroupBox, QFormLayout]:
        box = QGroupBox(self)
        form = QFormLayout(box)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(LABEL_ALIGN)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._groups.append((box, title_key))
        return box, form

    def _row(self, form: QFormLayout, key: str, field: QWidget) -> None:
        lbl = QLabel(field.parentWidget())
        lbl.setAlignment(LABEL_ALIGN)
        self._labels.append((lbl, key))
        self._form_labels.append(lbl)
        form.addRow(lbl, field)

    def load_options(self, opts: BccotOptions) -> None:
        self.ot_mode_combo.setCurrentIndex(max(0, self.ot_mode_combo.findData(opts.ot_mode)))
        self.ca2_spin.setValue(float(opts.ca2_daily_cap))
        self.ca3_spin.setValue(float(opts.ca3_daily_cap))
        self.ca4_spin.setValue(float(opts.ca4_daily_cap))

    def options(self) -> BccotOptions:
        return BccotOptions(
            ot_mode=OtMode(self.ot_mode_combo.currentData()),
            ca2_daily_cap=Decimal(str(round(self.ca2_spin.value(), 1))),
            ca3_daily_cap=Decimal(str(round(self.ca3_spin.value(), 1))),
            ca4_daily_cap=Decimal(str(round(self.ca4_spin.value(), 1))),
        )

    def label_column_width(self) -> int:
        return self._form_labels[0].width() if self._form_labels else 0

    def _sync_label_width(self) -> None:
        scale = max(0.5, self.font().pointSizeF() / BASE_POINT_SIZE) if self.font().pointSizeF() > 0 else 1.0
        metrics = QFontMetrics(self.font())
        widest = max((metrics.horizontalAdvance(lbl.text()) for lbl in self._form_labels), default=0)
        width = max(int(LABEL_BASE_WIDTH * scale), widest + 8)
        for lbl in self._form_labels:
            lbl.setFixedWidth(width)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("timesheet_ui.opt.title"))
        for box, key in self._groups:
            box.setTitle(t_button(key))
        for lbl, key in self._labels:
            lbl.setText(t(key))
        _translate_combo(self.ot_mode_combo, OT_MODE_OPTIONS)
        suffix = t("timesheet_ui.opt.hours_suffix")
        for spin in (self.ca2_spin, self.ca3_spin, self.ca4_spin):
            spin.setSuffix(suffix)
        self.restore_btn.setText(t_button("settings.restore_defaults"))
        self.ok_btn.setText(t_button("common.ok"))
        self.cancel_btn.setText(t_button("common.cancel"))
        self._sync_label_width()
