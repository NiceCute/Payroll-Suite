"""Thanh xử lý tường minh NV không có trong bảng lương đối chiếu khi đổi kỳ ``C2/C3`` trên Tab 2 (A-14).

- Ẩn hoàn toàn khi không đổi kỳ hoặc mọi NV đều có trong bảng lương đối chiếu.
- Khi hiện: không bao giờ chọn sẵn phương án; cho phép chọn từng NV (``Giữ nguyên`` / ``Xóa trắng công``)
  hoặc áp dụng nhanh theo nhóm sau hộp thoại xác nhận (mặc định nút ``Hủy``).
- Giữ chuẩn thẩm mỹ M5.1 (viền dịu, không chữ cứng, hỗ trợ song ngữ VI/EN & ``vni_preview``).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from gui.i18n import i18n, t, t_button
from gui.widgets.wheel_guard import guard_wheel
from workflows.timesheet_workflow import (
    MISSING_REF_CLEAR,
    MISSING_REF_KEEP,
    BccotSession,
)

_ACTION_KEYS: tuple[tuple[str, str], ...] = (
    ("", "drawer.choose_action"),
    (MISSING_REF_KEEP, "timesheet_ui.missing_ref.action_keep"),
    (MISSING_REF_CLEAR, "timesheet_ui.missing_ref.action_clear"),
)


class MissingRefBar(QFrame):
    """Khung xác nhận phương án cho các NV ``NOT_IN_REFERENCE`` khi đổi kỳ chấm công (A-14)."""

    employee_resolved = Signal(int, str)  # (emp_index, "" | "KEEP" | "CLEAR")
    bulk_resolved = Signal(str)  # ("KEEP" | "CLEAR") — chỉ phát sau khi người dùng bấm xác nhận

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WarnBanner")
        self._session: BccotSession | None = None
        self._vni_preview = True
        self._combos: dict[int, QComboBox] = {}
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.bulk_combo = guard_wheel(QComboBox(self))
        self.bulk_combo.setMinimumWidth(168)
        self.bulk_combo.currentIndexChanged.connect(self._sync_bulk_btn)
        self.bulk_apply_btn = QPushButton(self)
        self.bulk_apply_btn.setEnabled(False)
        self.bulk_apply_btn.clicked.connect(self._apply_bulk)
        header.addWidget(self.summary_label, 1)
        header.addWidget(self.bulk_combo)
        header.addWidget(self.bulk_apply_btn)
        root.addLayout(header)

        self.table = QTableWidget(0, 3, self)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setMaximumHeight(132)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 110)
        self.table.setColumnWidth(2, 185)
        root.addWidget(self.table)

        self.hide()
        self.retranslate_ui()
        i18n.language_changed.connect(self.retranslate_ui)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.bulk_combo.setEnabled(not busy)
        self.table.setEnabled(not busy)
        self._sync_bulk_btn()

    def set_session(self, session: BccotSession | None, vni_preview: bool = True) -> None:
        self._session = session
        self._vni_preview = vni_preview
        self._rebuild()

    def _populate_combo(self, combo: QComboBox, selected: str = "") -> None:
        combo.blockSignals(True)
        combo.clear()
        for code, key in _ACTION_KEYS:
            combo.addItem(t(key), code)
        idx = combo.findData(selected)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)

    def _rebuild(self) -> None:
        self._combos.clear()
        sess = self._session
        employees = sess.missing_ref_employees() if (sess is not None and sess.period_changed) else []
        if not employees or sess is None:
            self.table.setRowCount(0)
            self.hide()
            return
        pending = len(sess.unresolved_missing_ref())
        self.summary_label.setText(t(
            "timesheet_ui.missing_ref.banner",
            total=len(employees),
            pending=pending,
        ))
        self._populate_combo(self.bulk_combo, "")
        self.table.setRowCount(len(employees))
        for row, emp in enumerate(employees):
            id_item = QTableWidgetItem(emp.employee_id)
            id_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            name_val = emp.name if self._vni_preview else (emp.raw_name or emp.name)
            name_item = QTableWidgetItem(name_val)
            name_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 0, id_item)
            self.table.setItem(row, 1, name_item)

            combo = guard_wheel(QComboBox(self.table))
            self._populate_combo(combo, sess.missing_ref_actions.get(emp.index, ""))
            combo.currentIndexChanged.connect(
                lambda _i, emp_idx=emp.index, c=combo: self.employee_resolved.emit(emp_idx, str(c.currentData() or "")),
            )
            self.table.setCellWidget(row, 2, combo)
            self._combos[emp.index] = combo
        visible_rows = min(len(employees), 3)
        self.table.setFixedHeight(self.table.horizontalHeader().height() + visible_rows * 30 + 6)
        self.show()
        self._sync_bulk_btn()

    def _sync_bulk_btn(self) -> None:
        chosen = str(self.bulk_combo.currentData() or "")
        self.bulk_apply_btn.setEnabled((not self._busy) and bool(chosen))

    def _apply_bulk(self) -> None:
        action = str(self.bulk_combo.currentData() or "")
        if not action or self._session is None:
            return
        count = len(self._session.missing_ref_employees())
        action_label = t(
            "timesheet_ui.missing_ref.action_keep" if action == MISSING_REF_KEEP
            else "timesheet_ui.missing_ref.action_clear",
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("timesheet_ui.missing_ref.confirm_title"))
        box.setText(t("timesheet_ui.missing_ref.confirm_text", action=action_label, count=count))
        ok_btn = box.addButton(t_button("timesheet_ui.missing_ref.btn_apply_all"), QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole))
        box.exec()
        if box.clickedButton() is ok_btn:
            self.bulk_resolved.emit(action)

    def retranslate_ui(self) -> None:
        self.table.setHorizontalHeaderLabels([
            t("timesheet.col.employee_id"),
            t("timesheet.col.name"),
            t("drawer.col.action"),
        ])
        self.bulk_apply_btn.setText(t_button("timesheet_ui.missing_ref.btn_apply_all"))
        self._rebuild()
