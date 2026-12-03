"""Cửa sổ Cài đặt toàn cục (Toolbar → ⚙ Cài đặt) — đúng 2 tab theo MASTER_SPEC Mục 5.3.

KHÔNG chứa cấu hình file Excel / Mapping (những thứ đó nằm trong từng tab nghiệp vụ).
Dialog chỉ đọc/trả về giá trị theo khóa chấm; ``MainWindow`` chịu trách nhiệm lưu & áp dụng.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLabel, QPushButton, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from core.settings_store import DEFAULT_SETTINGS
from gui.i18n import i18n, t, t_button
from gui.theme import BASE_POINT_SIZE, FONT_SCALES, normalize_scale
from gui.widgets.wheel_guard import guard_wheel_tree

MIN_RETENTION_DAYS = 7
LABEL_BASE_WIDTH = 255  # độ rộng cột nhãn chung cho MỌI nhóm ở cả 2 tab (nhân theo cỡ chữ)
LABEL_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
MAX_RETENTION_DAYS = 3650

SETTINGS_KEYS: tuple[str, ...] = (
    "ui.theme",
    "ui.font_scale",
    "ui.language",
    "ui.row_density",
    "ui.zebra_rows",
    "accounting.thousand_separator",
    "accounting.zero_display",
    "accounting.vni_preview",
    "accounting.freeze_columns",
    "accounting.confirm_before_execute",
    "accounting.auto_open_output",
    "accounting.backup_retention_days",
)

THEME_OPTIONS = (("light", "settings.theme.light"), ("dark", "settings.theme.dark"), ("system", "settings.theme.system"))
LANGUAGE_OPTIONS = (("vi", "settings.language.vi"), ("en", "settings.language.en"))
DENSITY_OPTIONS = (("compact", "settings.row_density.compact"), ("comfortable", "settings.row_density.comfortable"))
SEPARATOR_OPTIONS = ((".", "settings.thousand_sep.dot"), (",", "settings.thousand_sep.comma"))
ZERO_OPTIONS = (("dash", "settings.zero_display.dash"), ("zero", "settings.zero_display.zero"))

Options = Sequence[tuple[Any, str]]


def default_value(dotted_key: str) -> Any:
    node: Any = DEFAULT_SETTINGS
    for part in dotted_key.split("."):
        node = node[part]
    return node


def _make_combo(parent: QWidget, options: Options) -> QComboBox:
    combo = QComboBox(parent)
    for data, _key in options:
        combo.addItem("", data)
    return combo


def _translate_combo(combo: QComboBox, options: Options) -> None:
    for index, (_data, key) in enumerate(options):
        combo.setItemText(index, t(key))


def _select(combo: QComboBox, value: Any) -> None:
    index = combo.findData(value)
    combo.setCurrentIndex(index if index >= 0 else 0)


class SettingsDialog(QDialog):
    def __init__(self, values: Mapping[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(720)
        self._labels: list[tuple[QLabel, str]] = []
        self._form_labels: list[QLabel] = []  # nhãn cột trái — cùng 1 độ rộng để ô chọn thẳng 1 trục dọc
        self._groups: list[tuple[QGroupBox, str]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_view_tab(), "")
        self.tabs.addTab(self._build_accounting_tab(), "")
        layout.addWidget(self.tabs, 1)
        self.scope_note = QLabel(self)
        self.scope_note.setProperty("role", "hint")
        self.scope_note.setWordWrap(True)
        layout.addWidget(self.scope_note)

        self.buttons = QDialogButtonBox(self)
        self.restore_button = QPushButton(self)
        self.ok_button = QPushButton(self)
        self.ok_button.setDefault(True)
        self.cancel_button = QPushButton(self)
        self.buttons.addButton(self.restore_button, QDialogButtonBox.ButtonRole.ResetRole)
        self.buttons.addButton(self.ok_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.addButton(self.cancel_button, QDialogButtonBox.ButtonRole.RejectRole)
        self.restore_button.clicked.connect(self.restore_defaults)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.load_values({key: values.get(key, default_value(key)) for key in SETTINGS_KEYS})
        self.retranslate_ui()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    # ------------------------------------------------------------------ build
    def _group(self, parent: QWidget, title_key: str) -> tuple[QGroupBox, QFormLayout]:
        box = QGroupBox(parent)
        form = QFormLayout(box)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(LABEL_ALIGN)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._groups.append((box, title_key))
        return box, form

    def _row(self, form: QFormLayout, label_key: str, field: QWidget) -> None:
        label = self._form_label(field.parentWidget())
        self._labels.append((label, label_key))
        form.addRow(label, field)

    def _form_label(self, parent: QWidget | None) -> QLabel:
        label = QLabel(parent)
        label.setAlignment(LABEL_ALIGN)
        self._form_labels.append(label)
        return label

    def _hint_row(self, form: QFormLayout, parent: QWidget, key: str) -> None:
        """Dòng gợi ý nằm dưới ô chọn: cột trái là nhãn trống cùng độ rộng → gợi ý thẳng trục với ô chọn."""
        form.addRow(self._form_label(parent), self._hint(parent, key))

    def _sync_label_width(self) -> None:
        scale = max(0.5, self.font().pointSizeF() / BASE_POINT_SIZE) if self.font().pointSizeF() > 0 else 1.0
        metrics = QFontMetrics(self.font())
        widest = max((metrics.horizontalAdvance(label.text()) for label in self._form_labels), default=0)
        width = max(int(LABEL_BASE_WIDTH * scale), widest + 8)
        for label in self._form_labels:
            label.setFixedWidth(width)

    def label_column_width(self) -> int:
        return self._form_labels[0].width() if self._form_labels else 0

    def _hint(self, parent: QWidget, key: str) -> QLabel:
        label = QLabel(parent)
        label.setProperty("role", "hint")
        label.setWordWrap(True)
        self._labels.append((label, key))
        return label

    def _build_view_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 14, 12, 12)
        appearance, form = self._group(page, "settings.group.appearance")
        self.theme_combo = _make_combo(appearance, THEME_OPTIONS)
        self.font_scale_combo = QComboBox(appearance)
        for scale in FONT_SCALES:
            self.font_scale_combo.addItem("", scale)
        self.language_combo = _make_combo(appearance, LANGUAGE_OPTIONS)
        self._row(form, "settings.theme", self.theme_combo)
        self._row(form, "settings.font_scale", self.font_scale_combo)
        self._hint_row(form, appearance, "settings.font_scale_hint")
        self._row(form, "settings.language", self.language_combo)
        table, table_form = self._group(page, "settings.group.table")
        self.density_combo = _make_combo(table, DENSITY_OPTIONS)
        self.zebra_check = QCheckBox(table)
        self._row(table_form, "settings.row_density", self.density_combo)
        table_form.addRow(self.zebra_check)
        layout.addWidget(appearance)
        layout.addWidget(table)
        layout.addStretch(1)
        return page

    def _build_accounting_tab(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 14, 12, 12)
        number, form = self._group(page, "settings.group.number")
        self.separator_combo = _make_combo(number, SEPARATOR_OPTIONS)
        self.zero_combo = _make_combo(number, ZERO_OPTIONS)
        self.vni_check = QCheckBox(number)
        self.freeze_check = QCheckBox(number)
        self._row(form, "settings.thousand_sep", self.separator_combo)
        self._row(form, "settings.zero_display", self.zero_combo)
        form.addRow(self.vni_check)
        form.addRow(self.freeze_check)
        safety, safety_form = self._group(page, "settings.group.safety")
        self.confirm_check = QCheckBox(safety)
        self.auto_open_check = QCheckBox(safety)
        self.retention_spin = QSpinBox(safety)
        self.retention_spin.setRange(MIN_RETENTION_DAYS, MAX_RETENTION_DAYS)
        safety_form.addRow(self.confirm_check)
        safety_form.addRow(self.auto_open_check)
        self._row(safety_form, "settings.backup_retention", self.retention_spin)
        self._hint_row(safety_form, safety, "settings.backup_retention_hint")
        for check in (self.vni_check, self.freeze_check, self.confirm_check, self.auto_open_check):
            check.setMinimumHeight(24)
        layout.addWidget(number)
        layout.addWidget(safety)
        layout.addStretch(1)
        return page

    # -------------------------------------------------------------------- API
    def load_values(self, values: Mapping[str, Any]) -> None:
        _select(self.theme_combo, values.get("ui.theme"))
        _select(self.font_scale_combo, normalize_scale(values.get("ui.font_scale")))
        _select(self.language_combo, values.get("ui.language"))
        _select(self.density_combo, values.get("ui.row_density"))
        self.zebra_check.setChecked(bool(values.get("ui.zebra_rows")))
        _select(self.separator_combo, values.get("accounting.thousand_separator"))
        _select(self.zero_combo, values.get("accounting.zero_display"))
        self.vni_check.setChecked(bool(values.get("accounting.vni_preview")))
        self.freeze_check.setChecked(bool(values.get("accounting.freeze_columns")))
        self.confirm_check.setChecked(bool(values.get("accounting.confirm_before_execute")))
        self.auto_open_check.setChecked(bool(values.get("accounting.auto_open_output")))
        try:
            retention = int(values.get("accounting.backup_retention_days") or 0)
        except (TypeError, ValueError):
            retention = int(default_value("accounting.backup_retention_days"))
        self.retention_spin.setValue(max(MIN_RETENTION_DAYS, min(MAX_RETENTION_DAYS, retention)))

    def values(self) -> dict[str, Any]:
        return {
            "ui.theme": self.theme_combo.currentData(),
            "ui.font_scale": float(self.font_scale_combo.currentData()),
            "ui.language": self.language_combo.currentData(),
            "ui.row_density": self.density_combo.currentData(),
            "ui.zebra_rows": self.zebra_check.isChecked(),
            "accounting.thousand_separator": self.separator_combo.currentData(),
            "accounting.zero_display": self.zero_combo.currentData(),
            "accounting.vni_preview": self.vni_check.isChecked(),
            "accounting.freeze_columns": self.freeze_check.isChecked(),
            "accounting.confirm_before_execute": self.confirm_check.isChecked(),
            "accounting.auto_open_output": self.auto_open_check.isChecked(),
            "accounting.backup_retention_days": self.retention_spin.value(),
        }

    def restore_defaults(self) -> None:
        self.load_values({key: default_value(key) for key in SETTINGS_KEYS})

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("settings.title"))
        self.tabs.setTabText(0, t_button("settings.tab.view"))
        self.tabs.setTabText(1, t_button("settings.tab.accounting"))
        for box, key in self._groups:
            box.setTitle(t_button(key))
        for label, key in self._labels:
            label.setText(t(key))
        _translate_combo(self.theme_combo, THEME_OPTIONS)
        _translate_combo(self.language_combo, LANGUAGE_OPTIONS)
        _translate_combo(self.density_combo, DENSITY_OPTIONS)
        _translate_combo(self.separator_combo, SEPARATOR_OPTIONS)
        _translate_combo(self.zero_combo, ZERO_OPTIONS)
        for index, scale in enumerate(FONT_SCALES):
            self.font_scale_combo.setItemText(index, t("settings.font_scale_item", percent=round(scale * 100)))
        self.zebra_check.setText(t_button("settings.zebra"))
        self.vni_check.setText(t_button("settings.vni_preview"))
        self.freeze_check.setText(t_button("settings.freeze_columns"))
        self.confirm_check.setText(t_button("settings.confirm_execute"))
        self.auto_open_check.setText(t_button("settings.auto_open_output"))
        self.retention_spin.setSuffix(t("settings.backup_retention_suffix"))
        self.scope_note.setText(t("settings.scope_note"))
        self.restore_button.setText(t_button("settings.restore_defaults"))
        self.ok_button.setText(t_button("common.ok"))
        self.cancel_button.setText(t_button("common.cancel"))
        self._sync_label_width()
