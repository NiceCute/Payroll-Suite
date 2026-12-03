"""Ngăn Ngoại lệ (Exception Drawer): chọn phương án từng dòng + "Xử lý nhanh theo nhóm" + Tra cứu mã X1–X10.
Màu tiết chế: cột ``Mã`` đơn sắc trung tính, chỉ cột ``Mức độ`` mang nhãn màu dịu (Cảnh báo / Lỗi / Chặn).

Luật X5 (và mọi mã khác): KHÔNG BAO GIỜ chọn sẵn. Mỗi dòng mở đầu bằng "— Chọn phương án —";
áp dụng theo nhóm chỉ chạy sau khi người dùng chủ động chọn nhóm + phương án và bấm xác nhận.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QSizePolicy,
    QStackedLayout, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from gui.dialogs.exception_guide_dialog import ExceptionGuideDialog, code_quick_tooltip
from gui.i18n import i18n, t, t_button
from gui.icons import glyph_icon
from gui.theme import active_palette
from gui.widgets.badge_delegate import AccountingItemDelegate, BADGE_TONE_ROLE, tone_for_exception
from gui.widgets.table_helpers import paused_updates, repolish, reset_table_scroll
from gui.widgets.wheel_guard import guard_wheel, guard_wheel_tree

COL_CODE, COL_SEVERITY, COL_ACTION, COL_MESSAGE = range(4)  # "Phương án" đứng trước "Nội dung" để luôn thấy
INITIAL_COLUMN_WIDTHS = (78, 128, 212, 360)
HEADER_KEYS = ("drawer.col.code", "drawer.col.severity", "drawer.col.action", "drawer.col.message")
ALIGN_CENTER = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
ALIGN_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
COLUMN_ALIGNMENTS: tuple[Qt.AlignmentFlag, ...] = (ALIGN_CENTER, ALIGN_CENTER, ALIGN_LEFT, ALIGN_LEFT)
BADGE_WIDTH = 44
CODE_TONE = "neutral"  # Cột Mã: chữ đậm đơn sắc trên nền xám rất nhẹ — màu ngữ nghĩa CHỈ nằm ở cột Mức độ
ICON_SIZE = 16

ConfirmCallback = Callable[[str, str, int], bool]


@dataclass
class ExceptionItem:
    """1 dòng ngoại lệ hiển thị trên ngăn (``message`` đã dịch sẵn bởi tầng nghiệp vụ)."""

    exception_id: str
    code: str
    severity: str
    message: str
    allowed_actions: tuple[str, ...] = ()
    selected_action: str | None = None

    @property
    def resolved(self) -> bool: return self.selected_action is not None


def _fill_action_combo(combo: QComboBox, actions: Sequence[str], selected: str | None) -> None:
    combo.blockSignals(True)
    combo.clear()
    combo.addItem(t("drawer.choose_action"), None)
    for action in actions:
        combo.addItem(t(f"action.{action}"), action)
    combo.setCurrentIndex(max(0, combo.findData(selected) if selected is not None else 0))
    combo.blockSignals(False)


class ExceptionDrawer(QFrame):
    resolution_changed = Signal(str, str)  # (exception_id, action) — "" nghĩa là bỏ chọn
    bulk_applied = Signal(str, str, list)  # (code, action, [exception_id]) — chỉ sau khi xác nhận
    collapsed_changed = Signal(bool)
    popout_requested = Signal(bool)  # True = tách cửa sổ, False = gắn lại

    def __init__(self, parent: QWidget | None = None, confirm: ConfirmCallback | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Drawer")
        self._items: list[ExceptionItem] = []
        self._combos: list[QComboBox] = []
        self._collapsed, self._popped, self._icon_color = False, False, "#5B6573"
        self._confirm: ConfirmCallback = confirm or self._ask_confirmation
        self._stack = QStackedLayout(self)
        self._stack.addWidget(self._build_expanded_page())
        self._stack.addWidget(self._build_collapsed_page())
        self.refresh_icons(self._icon_color)
        self.retranslate_ui()
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    def _build_expanded_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(10, 7, 6, 7)
        header.setSpacing(6)
        self.title_label, self.pending_label = QLabel(page), QLabel(page)
        self.title_label.setObjectName("DrawerTitle")
        self.pending_label.setObjectName("DrawerPending")
        self.pending_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.guide_button, self.popout_button, self.collapse_button = QToolButton(page), QToolButton(page), QToolButton(page)
        self.guide_button.setObjectName("DrawerGuideBtn")
        self.guide_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.guide_button.setIconSize(QSize(14, 14))
        self.guide_button.clicked.connect(self.open_guide_dialog)
        self.popout_button.clicked.connect(lambda: self.popout_requested.emit(not self._popped))
        self.collapse_button.clicked.connect(lambda: self.set_collapsed(True))
        for btn in (self.title_label, self.pending_label):
            header.addWidget(btn)
        header.addStretch(1)
        for btn in (self.guide_button, self.popout_button, self.collapse_button):
            header.addWidget(btn)
        layout.addLayout(header)

        self.table = QTableWidget(0, 4, page)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setWordWrap(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.setAutoScroll(False)
        self.table.setItemDelegate(AccountingItemDelegate(self.table))
        hheader = self.table.horizontalHeader()
        hheader.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hheader.setStretchLastSection(False)
        hheader.setHighlightSections(False)
        for col, (w, align) in enumerate(zip(INITIAL_COLUMN_WIDTHS, COLUMN_ALIGNMENTS)):
            hdr = QTableWidgetItem()
            hdr.setTextAlignment(align)
            self.table.setHorizontalHeaderItem(col, hdr)
            self.table.setColumnWidth(col, w)
        layout.addWidget(self.table, 1)

        self.set_zero_hint = QLabel(page)
        self.set_zero_hint.setObjectName("DrawerHint")
        self.set_zero_hint.setWordWrap(True)
        self.set_zero_hint.hide()
        layout.addWidget(self.set_zero_hint)

        bulk = QFrame(page)
        bulk.setObjectName("DrawerBulk")
        bulk_layout = QVBoxLayout(bulk)
        bulk_layout.setContentsMargins(12, 8, 12, 10)
        self.bulk_label = QLabel(bulk)
        self.bulk_label.setProperty("role", "section")
        row = QHBoxLayout()
        self.bulk_group_combo, self.bulk_action_combo = QComboBox(bulk), QComboBox(bulk)
        for combo in (self.bulk_group_combo, self.bulk_action_combo):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(10)
        self.bulk_apply_button = QPushButton(bulk)
        self.bulk_apply_button.setProperty("primary", True)
        self.bulk_group_combo.currentIndexChanged.connect(self._on_bulk_group_changed)
        self.bulk_action_combo.currentIndexChanged.connect(self._update_bulk_button)
        self.bulk_apply_button.clicked.connect(self._on_bulk_apply)
        row.addWidget(self.bulk_group_combo, 1)
        row.addWidget(self.bulk_action_combo, 1)
        apply_row = QHBoxLayout()
        apply_row.addStretch(1)
        apply_row.addWidget(self.bulk_apply_button)
        for part in (self.bulk_label, row, apply_row):
            bulk_layout.addWidget(part) if isinstance(part, QWidget) else bulk_layout.addLayout(part)
        layout.addWidget(bulk)
        return page

    def _build_collapsed_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 8, 4, 8)
        self.badge_button = QToolButton(page)
        self.badge_button.setObjectName("DrawerBadge")
        self.badge_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.badge_button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.badge_button.clicked.connect(lambda: self.set_collapsed(False))
        layout.addWidget(self.badge_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        return page

    def set_items(self, items: Sequence[ExceptionItem]) -> None:
        self._items, self._combos = list(items), []
        with paused_updates(self.table):
            self.table.setRowCount(len(self._items))
            for row, item in enumerate(self._items):
                tone = tone_for_exception(item.code, item.severity)
                tip = code_quick_tooltip(item.code, item.severity) or item.message
                for col, text, cell_tone, cell_tip in (
                    (COL_CODE, item.code, CODE_TONE, tip),
                    (COL_SEVERITY, t(f"severity.{item.severity}"), tone, tip),
                    (COL_MESSAGE, item.message, None, item.message),
                ):
                    cell = QTableWidgetItem(text)
                    cell.setTextAlignment(COLUMN_ALIGNMENTS[col])
                    if cell_tone is not None:
                        cell.setData(BADGE_TONE_ROLE, cell_tone)
                    cell.setToolTip(cell_tip)
                    self.table.setItem(row, col, cell)
                combo = guard_wheel(QComboBox(self.table))
                if item.allowed_actions:
                    _fill_action_combo(combo, item.allowed_actions, item.selected_action)
                    combo.currentIndexChanged.connect(lambda _i, r=row: self._on_row_action_changed(r))
                else:
                    combo.addItem(t("drawer.no_action"), None)
                    combo.setEnabled(False)
                self.table.setCellWidget(row, COL_ACTION, combo)
                self._combos.append(combo)
        reset_table_scroll(self.table)
        self._rebuild_bulk_groups()
        self._refresh_summary()

    def items(self) -> list[ExceptionItem]: return list(self._items)
    def action_combo(self, row: int) -> QComboBox: return self._combos[row]
    def pending_count(self) -> int: return sum(1 for item in self._items if not item.resolved)
    def open_guide_dialog(self) -> int: return ExceptionGuideDialog(self.window()).exec()
    def is_collapsed(self) -> bool: return self._collapsed
    def is_popped(self) -> bool: return self._popped

    def set_collapsed(self, collapsed: bool) -> None:
        collapsed = bool(collapsed) and not self._popped
        if collapsed != self._collapsed:
            self._collapsed = collapsed
            self._stack.setCurrentIndex(1 if collapsed else 0)
            self.collapsed_changed.emit(collapsed)

    def set_popped(self, popped: bool) -> None:
        self._popped = bool(popped)
        self.collapse_button.setVisible(not self._popped)
        self.refresh_icons(self._icon_color)
        self.retranslate_ui()

    def refresh_icons(self, color: str) -> None:
        self._icon_color = color
        pal = active_palette()
        self.guide_button.setIcon(glyph_icon("help", pal.accent, 14))
        self.popout_button.setIcon(glyph_icon("dock" if self._popped else "popout", color, ICON_SIZE))
        self.collapse_button.setIcon(glyph_icon("chevron_right", color, ICON_SIZE))
        badge_color = pal.success if (self._items and self.pending_count() == 0) else pal.warning
        self.badge_button.setIcon(glyph_icon("warning", badge_color, ICON_SIZE))

    def retranslate_ui(self) -> None:
        for col, key in enumerate(HEADER_KEYS):
            header_item = self.table.horizontalHeaderItem(col)
            if header_item is not None:
                header_item.setText(t(key))
        self.title_label.setText(t("drawer.title"))
        self.guide_button.setText(t_button("drawer.guide_btn"))
        self.guide_button.setToolTip(t("drawer.guide_tip"))
        self.bulk_label.setText(t("drawer.bulk.title"))
        self.bulk_apply_button.setText(t_button("drawer.bulk.apply"))
        self.set_zero_hint.setText(t("drawer.set_zero_warning"))
        self.popout_button.setToolTip(t("drawer.dock_tip") if self._popped else t("drawer.popout_tip"))
        self.collapse_button.setToolTip(t("drawer.collapse_tip"))
        for row, item in enumerate(self._items):
            tip = code_quick_tooltip(item.code, item.severity) or item.message
            if (code_cell := self.table.item(row, COL_CODE)) is not None:
                code_cell.setToolTip(tip)
            if (sev_cell := self.table.item(row, COL_SEVERITY)) is not None:
                sev_cell.setText(t(f"severity.{item.severity}"))
                sev_cell.setToolTip(tip)
            self._retranslate_combo(self._combos[row])
        self._retranslate_combo(self.bulk_action_combo)
        self._rebuild_bulk_groups()
        self._refresh_summary()

    @staticmethod
    def _retranslate_combo(combo: QComboBox) -> None:
        for index in range(combo.count()):
            action = combo.itemData(index)
            label = (t("drawer.choose_action") if combo.isEnabled() else t("drawer.no_action")) if action is None else t(f"action.{action}")
            combo.setItemText(index, label)

    def _refresh_summary(self) -> None:
        pending = self.pending_count()
        state = "empty" if not self._items else ("pending" if pending else "resolved")
        text = t("drawer.empty") if state == "empty" else (t("drawer.pending", count=pending) if pending else t("drawer.all_resolved"))
        self.pending_label.setText(text)
        self.pending_label.setProperty("state", state)
        repolish(self.pending_label)
        self.badge_button.setText(str(pending))
        self.badge_button.setProperty("state", "resolved" if state == "resolved" else "pending")
        repolish(self.badge_button)
        self.badge_button.setToolTip(t("drawer.expand_tip", count=pending))
        self._update_set_zero_hint()
        self.refresh_icons(self._icon_color)

    def _update_set_zero_hint(self) -> None:
        has_zero = any(i.selected_action == "SET_ZERO" for i in self._items) or self.bulk_action_combo.currentData() == "SET_ZERO"
        self.set_zero_hint.setVisible(has_zero)

    def _on_row_action_changed(self, row: int) -> None:
        action = self._combos[row].currentData()
        self._items[row].selected_action = action
        self._refresh_summary()
        self.resolution_changed.emit(self._items[row].exception_id, action or "")

    def _groups(self) -> dict[str, list[ExceptionItem]]:
        groups: dict[str, list[ExceptionItem]] = {}
        for item in self._items:
            if item.allowed_actions:
                groups.setdefault(item.code, []).append(item)
        return groups

    def _rebuild_bulk_groups(self) -> None:
        previous = self.bulk_group_combo.currentData()
        self.bulk_group_combo.blockSignals(True)
        self.bulk_group_combo.clear()
        self.bulk_group_combo.addItem(t("drawer.bulk.choose_group"), None)
        for code, members in self._groups().items():
            self.bulk_group_combo.addItem(t("drawer.bulk.group_item", code=code, count=len(members)), code)
        self.bulk_group_combo.setCurrentIndex(max(0, self.bulk_group_combo.findData(previous)) if previous is not None else 0)
        self.bulk_group_combo.blockSignals(False)
        self._on_bulk_group_changed()

    def _on_bulk_group_changed(self, *_args: object) -> None:
        code = self.bulk_group_combo.currentData()
        members = self._groups().get(code, []) if code is not None else []
        common = [a for a in members[0].allowed_actions if all(a in m.allowed_actions for m in members)] if members else []
        _fill_action_combo(self.bulk_action_combo, common, None)
        self.bulk_action_combo.setEnabled(bool(common))
        self._update_bulk_button()

    def _update_bulk_button(self, *_args: object) -> None:
        self.bulk_apply_button.setEnabled(self.bulk_group_combo.currentData() is not None and self.bulk_action_combo.currentData() is not None)
        self._update_set_zero_hint()

    def _on_bulk_apply(self) -> None:
        code, action = self.bulk_group_combo.currentData(), self.bulk_action_combo.currentData()
        if code is None or action is None:
            return
        rows = [row for row, item in enumerate(self._items) if item.code == code and action in item.allowed_actions]
        if not rows or not self._confirm(code, t(f"action.{action}"), len(rows)):
            return
        for row in rows:
            self._items[row].selected_action = action
            self._combos[row].blockSignals(True)
            self._combos[row].setCurrentIndex(self._combos[row].findData(action))
            self._combos[row].blockSignals(False)
        self.bulk_action_combo.setCurrentIndex(0)
        self._refresh_summary()
        self.bulk_applied.emit(code, action, [self._items[row].exception_id for row in rows])

    def _ask_confirmation(self, code: str, action_label: str, count: int) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("drawer.bulk.confirm_title"))
        box.setText(t("drawer.bulk.confirm_text", action=action_label, count=count, code=code))
        ok = box.addButton(t("common.ok"), QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole))
        box.exec()
        return box.clickedButton() is ok
