"""Hộp thoại Thêm / Sửa 1 mục ngày lễ hoặc ngày đi làm bù — trục nhãn trái cố định thẳng dọc chuẩn M5.1."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from gui.i18n import i18n, t, t_button
from gui.theme import BASE_POINT_SIZE
from gui.widgets.wheel_guard import guard_wheel_tree
from workflows.timesheet_workflow import (
    KIND_EXTRA,
    KIND_FIXED_SOLAR,
    KIND_LUNAR,
    KIND_WORKDAY_OVERRIDE,
    HolidayEntry,
)

LABEL_BASE_WIDTH = 170
LABEL_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
DEFAULT_KINDS: tuple[tuple[str, str], ...] = (
    (KIND_FIXED_SOLAR, "holiday.kind.fixed_solar"),
    (KIND_EXTRA, "holiday.kind.year_holiday"),
    (KIND_WORKDAY_OVERRIDE, "holiday.kind.workday_override"),
)


class HolidayEntryDialog(QDialog):
    """Biểu mẫu Thêm / Sửa 1 ngày lễ lặp hằng năm, ngày nghỉ theo năm, hoặc ngày đi làm bù."""

    def __init__(
        self,
        entry: HolidayEntry | None = None,
        default_year: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._editing = entry
        self._default_year = default_year or date.today().year
        self._labels: list[tuple[QLabel, str]] = []
        self._form_labels: list[QLabel] = []
        self._kind_options = list(DEFAULT_KINDS)
        if entry is not None and entry.kind == KIND_LUNAR:
            self._kind_options.insert(1, (KIND_LUNAR, "holiday.kind.lunar"))

        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(LABEL_ALIGN)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.kind_combo = QComboBox(self)
        for code, _key in self._kind_options:
            self.kind_combo.addItem("", code)
        self.kind_combo.currentIndexChanged.connect(self._sync_year_visibility)

        date_box = QWidget(self)
        date_row = QHBoxLayout(date_box)
        date_row.setContentsMargins(0, 0, 0, 0)
        date_row.setSpacing(6)
        self.day_spin = QSpinBox(date_box)
        self.day_spin.setRange(1, 31)
        self.month_spin = QSpinBox(date_box)
        self.month_spin.setRange(1, 12)
        self.year_spin = QSpinBox(date_box)
        self.year_spin.setRange(1900, 2100)
        self.sep1 = QLabel("/", date_box)
        self.sep2 = QLabel("/", date_box)
        date_row.addWidget(self.day_spin)
        date_row.addWidget(self.sep1)
        date_row.addWidget(self.month_spin)
        date_row.addWidget(self.sep2)
        date_row.addWidget(self.year_spin)
        date_row.addStretch(1)

        self.name_edit = QLineEdit(self)
        self.enabled_check = QCheckBox(self)
        self.enabled_check.setChecked(True)

        self._add_row(form, "holiday.entry.kind", self.kind_combo)
        self._add_row(form, "holiday.entry.date", date_box)
        self._add_row(form, "holiday.entry.name", self.name_edit)
        form.addRow(self._blank_label(), self.enabled_check)
        layout.addLayout(form)

        self.error_banner = QFrame(self)
        self.error_banner.setObjectName("WarnBanner")
        eb = QHBoxLayout(self.error_banner)
        eb.setContentsMargins(10, 6, 10, 6)
        self.error_label = QLabel(self.error_banner)
        self.error_label.setWordWrap(True)
        eb.addWidget(self.error_label, 1)
        self.error_banner.hide()
        layout.addWidget(self.error_banner)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_btn = QPushButton(self)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton(self)
        self.save_btn.setProperty("primary", True)
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.save_btn)
        layout.addLayout(btn_row)

        self._load_initial()
        self.retranslate_ui()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    def _blank_label(self) -> QLabel:
        lbl = QLabel(self)
        lbl.setAlignment(LABEL_ALIGN)
        self._form_labels.append(lbl)
        return lbl

    def _add_row(self, form: QFormLayout, key: str, field: QWidget) -> None:
        lbl = self._blank_label()
        self._labels.append((lbl, key))
        form.addRow(lbl, field)

    def _load_initial(self) -> None:
        if self._editing is None:
            self.kind_combo.setCurrentIndex(1)  # mặc định "Ngày nghỉ theo năm"
            self.day_spin.setValue(1)
            self.month_spin.setValue(1)
            self.year_spin.setValue(self._default_year)
            self.enabled_check.setChecked(True)
        else:
            idx = self.kind_combo.findData(self._editing.kind)
            self.kind_combo.setCurrentIndex(max(0, idx))
            self.day_spin.setValue(self._editing.day)
            self.month_spin.setValue(self._editing.month)
            self.year_spin.setValue(self._editing.year or self._default_year)
            self.name_edit.setText(self._editing.name)
            self.enabled_check.setChecked(self._editing.enabled)
        self._sync_year_visibility()

    def _sync_year_visibility(self, *_args: object) -> None:
        recurring = self.kind_combo.currentData() == KIND_FIXED_SOLAR
        self.sep2.setVisible(not recurring)
        self.year_spin.setVisible(not recurring)

    def _validate(self) -> HolidayEntry | None:
        kind = str(self.kind_combo.currentData())
        name = self.name_edit.text().strip()
        if not name:
            self._show_error(t("holiday.entry.err_name"))
            return None
        day, month = self.day_spin.value(), self.month_spin.value()
        year = None if kind == KIND_FIXED_SOLAR else self.year_spin.value()
        try:
            date(2025 if year is None else year, month, day)
        except ValueError:
            self._show_error(t("holiday.entry.err_date"))
            return None
        self.error_banner.hide()
        return HolidayEntry("", kind, name, month, day, year, self.enabled_check.isChecked())

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_banner.show()

    def _on_save(self) -> None:
        validated = self._validate()
        if validated is not None:
            self._result = validated
            self.accept()

    def result_entry(self) -> HolidayEntry:
        return self._result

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
        self.setWindowTitle(t("holiday.entry.edit_title" if self._editing else "holiday.entry.add_title"))
        for lbl, key in self._labels:
            lbl.setText(t(key))
        for idx, (_code, key) in enumerate(self._kind_options):
            self.kind_combo.setItemText(idx, t(key))
        self.name_edit.setPlaceholderText(t("holiday.entry.name_placeholder"))
        self.enabled_check.setText(t_button("holiday.entry.enabled"))
        self.save_btn.setText(t_button("common.ok"))
        self.cancel_btn.setText(t_button("common.cancel"))
        self._sync_label_width()
