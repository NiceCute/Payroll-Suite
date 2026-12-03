"""Hộp thoại Quản lý Ngày lễ Việt Nam tùy chỉnh (lưu tại ``data/vn_holidays_user.json`` qua ``timesheet_workflow``).

Hỗ trợ: lọc theo năm, Thêm / Sửa / Xóa, Bật/Tắt từng ngày lễ, lễ lặp hằng năm ``dd/mm``, ngày nghỉ theo năm
``dd/mm/yyyy``, ngày đi làm bù (override ngày thường), bật/tắt nghỉ bù Chủ nhật và Khôi phục mặc định.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from gui.dialogs.holiday_entry_dialog import HolidayEntryDialog
from gui.i18n import i18n, t, t_button
from gui.widgets.accounting_table import tabular_font
from gui.widgets.badge_delegate import AccountingItemDelegate, BADGE_TONE_ROLE
from gui.widgets.toast import show_error_dialog, show_toast
from gui.widgets.wheel_guard import guard_wheel_tree
from workflows.timesheet_workflow import (
    KIND_FIXED_SOLAR,
    KIND_LUNAR,
    KIND_WORKDAY_OVERRIDE,
    HolidayConfigSnapshot,
    HolidayEntry,
    delete_holiday_entry,
    list_holidays,
    restore_default_holidays,
    save_holiday_entry,
    set_holiday_compensation,
    toggle_holiday_entry,
)

COL_ENABLED, COL_DATE, COL_NAME, COL_KIND = range(4)
HEADER_KEYS = ("holiday.col.enabled", "holiday.col.date", "holiday.col.name", "holiday.col.kind")
COL_WIDTHS = (76, 130, 368, 196)
ALIGN_CENTER = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
ALIGN_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
COL_ALIGNMENTS = (ALIGN_CENTER, ALIGN_CENTER, ALIGN_LEFT, ALIGN_CENTER)


def _kind_key(kind: str) -> str:
    return {
        KIND_FIXED_SOLAR: "holiday.kind.short_fixed",
        KIND_LUNAR: "holiday.kind.short_lunar",
        KIND_WORKDAY_OVERRIDE: "holiday.kind.short_workday",
    }.get(kind, "holiday.kind.short_year")


def _kind_tone(kind: str) -> str:
    if kind == KIND_WORKDAY_OVERRIDE:
        return "accent"
    return "neutral"


class HolidayManagerDialog(QDialog):
    """Bảng quản lý ngày lễ tùy chỉnh cho Chấm công B_CC+OT."""

    holidays_changed = Signal()

    def __init__(
        self,
        initial_year: int | None = None,
        holidays_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._holidays_path = holidays_path
        self._selected_year: int | None = initial_year
        self._entries: list[HolidayEntry] = []
        self._modified = False
        self._loading = False

        self.setMinimumSize(760, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(10)

        self.subtitle_label = QLabel(self)
        self.subtitle_label.setProperty("role", "hint")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.year_label = QLabel(self)
        self.year_combo = QComboBox(self)
        self.year_combo.setMinimumWidth(140)
        self.year_combo.currentIndexChanged.connect(self._on_year_changed)
        self.add_btn = QPushButton(self)
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(self._on_add)
        top.addWidget(self.year_label)
        top.addWidget(self.year_combo)
        top.addStretch(1)
        top.addWidget(self.add_btn)
        layout.addLayout(top)

        self.compensate_check = QCheckBox(self)
        self.compensate_check.toggled.connect(self._on_compensate_toggled)
        layout.addWidget(self.compensate_check)

        self.table = QTableWidget(0, 4, self)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.setItemDelegate(AccountingItemDelegate(self.table))
        hheader = self.table.horizontalHeader()
        hheader.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hheader.setStretchLastSection(False)
        hheader.setHighlightSections(False)
        for col, (width, align) in enumerate(zip(COL_WIDTHS, COL_ALIGNMENTS)):
            item = QTableWidgetItem()
            item.setTextAlignment(align)
            self.table.setHorizontalHeaderItem(col, item)
            self.table.setColumnWidth(col, width)
        self.table.itemSelectionChanged.connect(self._update_row_buttons)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._on_edit())
        layout.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.edit_btn = QPushButton(self)
        self.edit_btn.clicked.connect(self._on_edit)
        self.delete_btn = QPushButton(self)
        self.delete_btn.clicked.connect(self._on_delete)
        self.restore_btn = QPushButton(self)
        self.restore_btn.clicked.connect(self._on_restore)
        self.close_btn = QPushButton(self)
        self.close_btn.setDefault(True)
        self.close_btn.clicked.connect(self.accept)
        bottom.addWidget(self.edit_btn)
        bottom.addWidget(self.delete_btn)
        bottom.addWidget(self.restore_btn)
        bottom.addStretch(1)
        bottom.addWidget(self.close_btn)
        layout.addLayout(bottom)

        self.retranslate_ui()
        self.reload()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    @property
    def was_modified(self) -> bool:
        return self._modified

    # ------------------------------------------------------------------ data
    def reload(self) -> None:
        self._loading = True
        try:
            try:
                all_snap = list_holidays(year=None, path=self._holidays_path)
            except Exception as exc:  # noqa: BLE001
                show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
                return
            self._rebuild_year_combo(all_snap)
            self.compensate_check.blockSignals(True)
            self.compensate_check.setChecked(all_snap.compensate_rest_day_holidays)
            self.compensate_check.blockSignals(False)
            filtered = list_holidays(year=self._selected_year, path=self._holidays_path)
            self._fill_table(filtered)
        finally:
            self._loading = False
        self._update_row_buttons()

    def _rebuild_year_combo(self, snapshot: HolidayConfigSnapshot) -> None:
        years = sorted(set(snapshot.available_years) | ({self._selected_year} if self._selected_year else set()))
        self.year_combo.blockSignals(True)
        self.year_combo.clear()
        self.year_combo.addItem(t("holiday.filter.all_years"), None)
        for y in years:
            self.year_combo.addItem(t("holiday.filter.year_item", year=y), y)
        idx = self.year_combo.findData(self._selected_year)
        self.year_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.year_combo.blockSignals(False)

    def _fill_table(self, snapshot: HolidayConfigSnapshot) -> None:
        self._entries = list(snapshot.entries)
        self.table.setRowCount(len(self._entries))
        num_font = tabular_font(self.font())
        for row, entry in enumerate(self._entries):
            box = QWidget(self.table)
            box_row = QHBoxLayout(box)
            box_row.setContentsMargins(0, 0, 0, 0)
            box_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
            check = QCheckBox(box)
            check.setChecked(entry.enabled)
            check.toggled.connect(lambda checked, eid=entry.entry_id: self._on_toggle(eid, checked))
            box_row.addWidget(check)
            self.table.setCellWidget(row, COL_ENABLED, box)

            date_item = QTableWidgetItem(entry.date_display)
            date_item.setTextAlignment(ALIGN_CENTER)
            date_item.setFont(num_font)
            self.table.setItem(row, COL_DATE, date_item)

            name_item = QTableWidgetItem(entry.name)
            name_item.setTextAlignment(ALIGN_LEFT)
            self.table.setItem(row, COL_NAME, name_item)

            kind_item = QTableWidgetItem(t(_kind_key(entry.kind)))
            kind_item.setTextAlignment(ALIGN_CENTER)
            kind_item.setData(BADGE_TONE_ROLE, _kind_tone(entry.kind))
            self.table.setItem(row, COL_KIND, kind_item)

    def _selected_entry(self) -> HolidayEntry | None:
        row = self.table.currentRow()
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def _update_row_buttons(self) -> None:
        has_sel = self._selected_entry() is not None
        self.edit_btn.setEnabled(has_sel)
        self.delete_btn.setEnabled(has_sel)

    def _mark_changed(self, toast_key: str) -> None:
        self._modified = True
        self.holidays_changed.emit()
        show_toast(self, t(toast_key), "success")

    # ----------------------------------------------------------------- events
    def _on_year_changed(self, _index: int) -> None:
        if self._loading:
            return
        self._selected_year = self.year_combo.currentData()
        self.reload()

    def _on_compensate_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        try:
            set_holiday_compensation(checked, path=self._holidays_path)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
            self.reload()
            return
        self._mark_changed("holiday.toast.saved")

    def _on_toggle(self, entry_id: str, enabled: bool) -> None:
        if self._loading:
            return
        try:
            toggle_holiday_entry(entry_id, enabled, path=self._holidays_path)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
            self.reload()
            return
        self._mark_changed("holiday.toast.saved")

    def _on_add(self) -> None:
        dialog = HolidayEntryDialog(None, self._selected_year or date.today().year, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            save_holiday_entry(dialog.result_entry(), path=self._holidays_path)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
            return
        self.reload()
        self._mark_changed("holiday.toast.added")

    def _on_edit(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        dialog = HolidayEntryDialog(entry, self._selected_year or entry.year or date.today().year, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            save_holiday_entry(dialog.result_entry(), original_id=entry.entry_id, path=self._holidays_path)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
            return
        self.reload()
        self._mark_changed("holiday.toast.saved")

    def _on_delete(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        if not self._ask(t("holiday.confirm.delete_title"),
                         t("holiday.confirm.delete_text", date=entry.date_display, name=entry.name)):
            return
        try:
            delete_holiday_entry(entry.entry_id, path=self._holidays_path)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
            return
        self.reload()
        self._mark_changed("holiday.toast.deleted")

    def _on_restore(self) -> None:
        if not self._ask(t("holiday.confirm.restore_title"), t("holiday.confirm.restore_text")):
            return
        try:
            restore_default_holidays(path=self._holidays_path)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.calendar_guidance"))
            return
        self.reload()
        self._mark_changed("holiday.toast.restored")

    def _ask(self, title: str, text: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(title)
        box.setText(text)
        ok = box.addButton(t("common.ok"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("holiday.title"))
        self.subtitle_label.setText(t("holiday.subtitle"))
        self.year_label.setText(t("holiday.filter.label"))
        self.add_btn.setText(t_button("holiday.btn.add"))
        self.compensate_check.setText(t_button("holiday.compensate_sunday"))
        self.edit_btn.setText(t_button("holiday.btn.edit"))
        self.delete_btn.setText(t_button("holiday.btn.delete"))
        self.restore_btn.setText(t_button("settings.restore_defaults"))
        self.close_btn.setText(t_button("common.close"))
        for col, key in enumerate(HEADER_KEYS):
            hdr = self.table.horizontalHeaderItem(col)
            if hdr is not None:
                hdr.setText(t(key))
        for row, entry in enumerate(self._entries):
            cell = self.table.item(row, COL_KIND)
            if cell is not None:
                cell.setText(t(_kind_key(entry.kind)))
        if self.year_combo.count() > 0:
            self.year_combo.setItemText(0, t("holiday.filter.all_years"))
            for idx in range(1, self.year_combo.count()):
                yr = self.year_combo.itemData(idx)
                if yr is not None:
                    self.year_combo.setItemText(idx, t("holiday.filter.year_item", year=yr))
