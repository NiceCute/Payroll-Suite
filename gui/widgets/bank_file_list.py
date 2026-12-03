"""Danh sách 1..n file mẫu ngân hàng đích dùng trong ``BankConfigPanel`` (Tab 1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from gui.dialogs.mapping_dialog import MappingTargetSpec
from gui.i18n import t, t_button
from gui.widgets.wheel_guard import guard_wheel
from workflows.bank_mapping import KIND_BANK
from workflows.bank_workflow import BankFileInput, BankType

BANK_TYPE_OPTIONS: tuple[tuple[BankType | None, str], ...] = (
    (None, "bank.type.auto"),
    (BankType.ACB, "bank.type.acb"),
    (BankType.THONG_THUONG, "bank.type.other"),
)


@dataclass
class BankFileEntry:
    key: str
    path: Path
    bank_type: BankType | None = None
    sheet_name: str | None = None
    overrides: dict[str, int] = field(default_factory=dict)


class BankFileListWidget(QWidget):
    """Bảng quản lý danh sách 1..n file NH đích (chọn loại Tự nhận diện / ACB / Ngoài ACB + Xóa)."""

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries: list[BankFileEntry] = []
        self._next_id = 1
        self._busy = False

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.table = QTableWidget(0, 3, self)
        self.table.setObjectName("BankFileList")
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setMaximumHeight(96)
        self.table.setMinimumHeight(64)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 160)
        self.table.setColumnWidth(2, 74)

        btns = QVBoxLayout()
        btns.setSpacing(4)
        self.add_btn = QPushButton(self)
        self.add_btn.clicked.connect(self._browse)
        self.clear_btn = QPushButton(self)
        self.clear_btn.clicked.connect(self.clear)
        btns.addWidget(self.add_btn)
        btns.addWidget(self.clear_btn)
        btns.addStretch(1)
        row.addWidget(self.table, 1)
        row.addLayout(btns)
        self.retranslate_ui()

    def count(self) -> int:
        return len(self._entries)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.add_btn.setEnabled(not busy)
        self.clear_btn.setEnabled((not busy) and bool(self._entries))
        self.table.setEnabled(not busy)

    def add_file(self, path: Path, bank_type: BankType | None = None) -> None:
        file_path = Path(path)
        if any(e.path.resolve() == file_path.resolve() for e in self._entries if e.path.exists() and file_path.exists()):
            return
        self._entries.append(BankFileEntry(f"bank:{self._next_id}", file_path, bank_type))
        self._next_id += 1
        self._rebuild()
        self.changed.emit()

    def clear(self) -> None:
        self._entries.clear()
        self._rebuild()
        self.changed.emit()

    def bank_inputs(self) -> list[BankFileInput]:
        return [BankFileInput(e.path, e.bank_type, e.sheet_name, dict(e.overrides) or None) for e in self._entries]

    def mapping_targets(self) -> list[MappingTargetSpec]:
        return [
            MappingTargetSpec(
                e.key, t("mapping.target_bank", name=e.path.name), e.path, KIND_BANK,
                sheet_name=e.sheet_name, overrides=dict(e.overrides), bank_type=e.bank_type,
            )
            for e in self._entries
        ]

    def apply_mappings(self, mappings: dict[str, tuple[str | None, dict[str, int]]]) -> None:
        for entry in self._entries:
            if entry.key in mappings:
                entry.sheet_name, entry.overrides = mappings[entry.key][0], dict(mappings[entry.key][1])

    def _browse(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, t("bank.pick_banks_title"), "", t("common.excel_filter"))
        for raw in files:
            self.add_file(Path(raw))

    def _remove(self, key: str) -> None:
        self._entries = [e for e in self._entries if e.key != key]
        self._rebuild()
        self.changed.emit()

    def _set_type(self, entry: BankFileEntry, combo: QComboBox) -> None:
        raw = combo.currentData()
        new_type = BankType(raw) if raw is not None else None
        if new_type is not entry.bank_type:
            entry.bank_type = new_type
            self.changed.emit()

    def _rebuild(self) -> None:
        self.table.setRowCount(len(self._entries))
        for row, entry in enumerate(self._entries):
            item = QTableWidgetItem(entry.path.name)
            item.setToolTip(str(entry.path))
            self.table.setItem(row, 0, item)

            combo = guard_wheel(QComboBox(self.table))
            for data, key in BANK_TYPE_OPTIONS:
                combo.addItem(t(key), data.value if data is not None else None)
            cur = entry.bank_type.value if entry.bank_type is not None else None
            combo.setCurrentIndex(max(0, combo.findData(cur)))
            combo.currentIndexChanged.connect(lambda _i, e=entry, c=combo: self._set_type(e, c))
            self.table.setCellWidget(row, 1, combo)

            rm = QPushButton(t_button("bank.btn.remove"), self.table)
            rm.clicked.connect(lambda _c=False, k=entry.key: self._remove(k))
            self.table.setCellWidget(row, 2, rm)
        self.clear_btn.setEnabled((not self._busy) and bool(self._entries))

    def retranslate_ui(self) -> None:
        self.add_btn.setText(t_button("bank.btn.add_bank"))
        self.clear_btn.setText(t_button("bank.btn.clear_banks"))
        self._rebuild()
