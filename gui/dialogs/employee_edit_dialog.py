"""Hộp thoại Thêm mới / Cập nhật 1 nhân sự — trục nhãn trái cố định thẳng dọc chuẩn M5.1."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from gui.i18n import i18n, t, t_button
from gui.theme import BASE_POINT_SIZE
from gui.widgets.wheel_guard import guard_wheel_tree
from workflows.master_workflow import (
    DirectoryValidationError,
    EmployeeFormData,
    save_directory_employee,
    suggest_transfer_name,
)

LABEL_BASE_WIDTH = 185
LABEL_ALIGN = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

BANK_TYPE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("", "directory.bank_type.none"),
    ("ACB", "directory.bank_type.ACB"),
    ("THONG_THUONG", "directory.bank_type.THONG_THUONG"),
)


class EmployeeEditDialog(QDialog):
    """Biểu mẫu Thêm / Sửa nhân sự với kiểm tra chuẩn hóa Số thẻ & Số TK qua tầng ``workflows/``."""

    def __init__(
        self,
        employee: Any | None = None,
        *,
        db_path: Path | None = None,
        backup_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._editing = employee
        self._db_path = db_path
        self._backup_dir = backup_dir
        self._saved_action: str = ""
        self._saved_employee: Any | None = None
        self._transfer_touched = employee is not None and bool(getattr(employee, "transfer_name_ascii", ""))
        self._labels: list[tuple[QLabel, str]] = []
        self._form_labels: list[QLabel] = []

        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(LABEL_ALIGN)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.id_edit = QLineEdit(self)
        self.name_edit = QLineEdit(self)
        self.transfer_edit = QLineEdit(self)
        self.account_edit = QLineEdit(self)
        self.bank_type_combo = QComboBox(self)
        for code, _key in BANK_TYPE_OPTIONS:
            self.bank_type_combo.addItem("", code)
        self.bank_code_edit = QLineEdit(self)
        self.bank_name_edit = QLineEdit(self)
        self.branch_edit = QLineEdit(self)
        self.department_edit = QLineEdit(self)
        self.reason_edit = QLineEdit(self)

        self._add_row(form, "directory.edit.employee_id", self.id_edit)
        self._add_row(form, "directory.edit.full_name", self.name_edit)
        self._add_row(form, "directory.edit.transfer_name", self.transfer_edit)
        self._add_row(form, "directory.edit.bank_account", self.account_edit)
        self._add_row(form, "directory.edit.bank_type", self.bank_type_combo)
        self._add_row(form, "directory.edit.bank_code", self.bank_code_edit)
        self._add_row(form, "directory.edit.bank_name", self.bank_name_edit)
        self._add_row(form, "directory.edit.branch_name", self.branch_edit)
        self._add_row(form, "directory.edit.department", self.department_edit)
        self._add_row(form, "directory.edit.reason", self.reason_edit)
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

        self.name_edit.textEdited.connect(self._on_name_edited)
        self.transfer_edit.textEdited.connect(self._on_transfer_edited)
        self._load_initial()
        self.retranslate_ui()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    # ------------------------------------------------------------------ helpers
    def _add_row(self, form: QFormLayout, key: str, field: QWidget) -> None:
        lbl = QLabel(self)
        lbl.setAlignment(LABEL_ALIGN)
        self._form_labels.append(lbl)
        self._labels.append((lbl, key))
        form.addRow(lbl, field)

    def _load_initial(self) -> None:
        emp = self._editing
        if emp is None:
            return
        self.id_edit.setText(emp.employee_id)
        self.id_edit.setReadOnly(True)
        self.id_edit.setEnabled(False)
        self.name_edit.setText(emp.full_name_unicode)
        self.transfer_edit.setText(emp.transfer_name_ascii)
        self.account_edit.setText(emp.bank_account)
        bank_val = emp.target_bank_type.value if emp.target_bank_type else ""
        idx = self.bank_type_combo.findData(bank_val)
        self.bank_type_combo.setCurrentIndex(max(0, idx))
        self.bank_code_edit.setText(emp.bank_code)
        self.bank_name_edit.setText(emp.bank_name)
        self.branch_edit.setText(emp.branch_name)
        self.department_edit.setText(emp.department)

    def _on_name_edited(self, text: str) -> None:
        if not self._transfer_touched:
            self.transfer_edit.setText(suggest_transfer_name(text))

    def _on_transfer_edited(self, text: str) -> None:
        self._transfer_touched = bool(text.strip())

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_banner.show()

    def _focus_field(self, field: str) -> None:
        targets = {
            "employee_id": self.id_edit,
            "full_name": self.name_edit,
            "bank_account": self.account_edit,
            "bank_code": self.bank_code_edit,
            "target_bank_type": self.bank_type_combo,
        }
        widget = targets.get(field)
        if widget is not None and widget.isEnabled():
            widget.setFocus()

    def _build_form_data(self) -> EmployeeFormData:
        return EmployeeFormData(
            employee_id=self.id_edit.text(),
            full_name_unicode=self.name_edit.text(),
            transfer_name_ascii=self.transfer_edit.text(),
            bank_account=self.account_edit.text(),
            bank_code=self.bank_code_edit.text(),
            bank_name=self.bank_name_edit.text(),
            branch_name=self.branch_edit.text(),
            target_bank_type=str(self.bank_type_combo.currentData() or ""),
            department=self.department_edit.text(),
            is_active=True if self._editing is None else bool(self._editing.is_active),
            full_name_vni="" if self._editing is None else str(self._editing.full_name_vni),
        )

    def _on_save(self) -> None:
        kwargs: dict[str, Any] = {"is_new": self._editing is None, "reason": self.reason_edit.text()}
        if self._db_path is not None:
            kwargs["db_path"] = self._db_path
        if self._backup_dir is not None:
            kwargs["backup_dir"] = self._backup_dir
        try:
            action, saved = save_directory_employee(self._build_form_data(), **kwargs)
        except DirectoryValidationError as exc:
            self._show_error(t(exc.message_key, **exc.params))
            self._focus_field(exc.field)
            return
        self.error_banner.hide()
        self._saved_action = action
        self._saved_employee = saved
        self.accept()

    # -------------------------------------------------------------------- API
    def saved_result(self) -> tuple[str, Any]:
        return self._saved_action, self._saved_employee

    def label_column_width(self) -> int:
        return self._form_labels[0].width() if self._form_labels else 0

    def _sync_label_width(self) -> None:
        scale = max(0.5, self.font().pointSizeF() / BASE_POINT_SIZE) if self.font().pointSizeF() > 0 else 1.0
        metrics = QFontMetrics(self.font())
        widest = max((metrics.horizontalAdvance(lbl.text()) for lbl in self._form_labels), default=0)
        width = max(int(LABEL_BASE_WIDTH * scale), widest + 8)
        for lbl in self._form_labels:
            lbl.setFixedWidth(width)

    def retranslate_ui(self, *_args: object) -> None:
        self.setWindowTitle(t("directory.edit.edit_title" if self._editing else "directory.edit.add_title"))
        for lbl, key in self._labels:
            lbl.setText(t(key))
        for idx, (_code, key) in enumerate(BANK_TYPE_OPTIONS):
            self.bank_type_combo.setItemText(idx, t(key))
        self.id_edit.setPlaceholderText(t("directory.edit.ph_id"))
        self.name_edit.setPlaceholderText(t("directory.edit.ph_name"))
        self.transfer_edit.setPlaceholderText(t("directory.edit.ph_transfer"))
        self.account_edit.setPlaceholderText(t("directory.edit.ph_account"))
        self.bank_code_edit.setPlaceholderText(t("directory.edit.ph_code"))
        self.reason_edit.setPlaceholderText(t("directory.edit.ph_reason"))
        self.save_btn.setText(t_button("directory.edit.save"))
        self.cancel_btn.setText(t_button("common.cancel"))
        self._sync_label_width()
