"""Dải thẻ tóm tắt KPI thanh lịch dùng chung cho Tab 1 (Chi hộ lương) & Tab 2 (Chấm công).

Tuân thủ thẩm mỹ M5.1: nền trung tính, viền mảnh, số liệu tabular rõ ràng, chấm màu ``●`` nhỏ tiết chế.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from gui.i18n import i18n, t
from gui.widgets.accounting_table import tabular_font

DOT_SIZE = 8


@dataclass(frozen=True)
class KpiSpec:
    key: str
    label_key: str
    show_dot: bool = False


class _KpiCard(QFrame):
    def __init__(self, spec: KpiSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("KpiCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(3)

        self.label = QLabel(self)
        self.label.setObjectName("KpiLabel")
        layout.addWidget(self.label)

        val_row = QHBoxLayout()
        val_row.setContentsMargins(0, 0, 0, 0)
        val_row.setSpacing(8)
        self.dot: QFrame | None = None
        if spec.show_dot:
            dot = QFrame(self)
            dot.setObjectName("KpiDot")
            dot.setFixedSize(DOT_SIZE, DOT_SIZE)
            dot.setProperty("tone", "neutral")
            val_row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
            self.dot = dot
        self.value_label = QLabel(self)
        self.value_label.setObjectName("KpiValue")
        self.value_label.setFont(tabular_font(self.font()))
        val_row.addWidget(self.value_label, 1)
        layout.addLayout(val_row)

        self.sub_label = QLabel(self)
        self.sub_label.setObjectName("KpiSub")
        self.sub_label.hide()
        layout.addWidget(self.sub_label)
        layout.addStretch(1)
        self.retranslate_ui()

    def set_value(self, text: str, subtext: str = "", tone: str = "neutral") -> None:
        self.value_label.setText(text)
        self.sub_label.setText(subtext)
        self.sub_label.setVisible(bool(subtext))
        if self.dot is not None and self.dot.property("tone") != tone:
            self.dot.setProperty("tone", tone)
            style = self.dot.style()
            style.unpolish(self.dot)
            style.polish(self.dot)

    def retranslate_ui(self) -> None:
        self.label.setText(t(self.spec.label_key))


class KpiStrip(QWidget):
    """Hàng thẻ tóm tắt ngang gọn gàng."""

    def __init__(self, specs: Sequence[KpiSpec], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cards: dict[str, _KpiCard] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        for spec in specs:
            card = _KpiCard(spec, self)
            self._cards[spec.key] = card
            row.addWidget(card, 1)
        i18n.language_changed.connect(self.retranslate_ui)

    def set_value(self, key: str, text: str, subtext: str = "", tone: str = "neutral") -> None:
        card = self._cards.get(key)
        if card is not None:
            card.set_value(text, subtext, tone)

    def value_text(self, key: str) -> str:
        card = self._cards.get(key)
        return card.value_label.text() if card is not None else ""

    def retranslate_ui(self) -> None:
        for card in self._cards.values():
            card.retranslate_ui()
