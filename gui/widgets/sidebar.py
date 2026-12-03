"""Sidebar trái kiểu Antigravity: Mở rộng 216px (icon + nhãn) / Thu gọn 56px (chỉ icon + tooltip).

Mục đang chọn có vạch chỉ báo dọc 3px màu xanh thương hiệu bên trái (trong QSS) và icon đổi màu
đồng bộ theo ``active_color`` (``palette.accent``). Widget chỉ phát tín hiệu; ``MainWindow`` lưu trạng thái.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize, QVariantAnimation, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from gui.i18n import i18n, t, t_button
from gui.icons import glyph_icon

EXPANDED_WIDTH = 216
COLLAPSED_WIDTH = 56
BUTTON_HEIGHT = 40
ICON_SIZE = 20
ANIMATION_MS = 160


@dataclass(frozen=True)
class NavItem:
    key: str
    label_key: str
    icon: str


NAV_ITEMS: tuple[NavItem, ...] = (
    NavItem("bank", "nav.bank", "bank"),
    NavItem("timesheet", "nav.timesheet", "timesheet"),
    NavItem("master", "nav.master", "master"),
    NavItem("reports", "nav.reports", "reports"),
)


class Sidebar(QFrame):
    """Thanh điều hướng 4 tab nghiệp vụ, có nút Thu gọn ở đáy."""

    current_changed = Signal(int)
    collapsed_changed = Signal(bool)

    def __init__(
        self,
        items: tuple[NavItem, ...] = NAV_ITEMS,
        collapsed: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._items = items
        self._collapsed = bool(collapsed)
        self._icon_color = "#5B6573"
        self._active_icon_color = "#2563EB"
        self._buttons: list[QPushButton] = []
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 10)
        layout.setSpacing(4)
        for index, item in enumerate(items):
            button = self._make_button(item.key)
            button.setCheckable(True)
            self._group.addButton(button, index)
            self._buttons.append(button)
            layout.addWidget(button)
        layout.addStretch(1)
        self._toggle_button = self._make_button("toggle")
        self._toggle_button.clicked.connect(self.toggle)
        layout.addWidget(self._toggle_button)

        self._group.idClicked.connect(self._on_clicked)
        if self._buttons:
            self._buttons[0].setChecked(True)

        self._animation = QVariantAnimation(self)
        self._animation.setDuration(ANIMATION_MS)
        self._animation.valueChanged.connect(lambda value: self.setFixedWidth(int(value)))

        self.setFixedWidth(self.target_width())
        self.refresh_icons(self._icon_color, self._active_icon_color)
        self.retranslate_ui()
        i18n.language_changed.connect(self.retranslate_ui)

    # ------------------------------------------------------------------ API
    def is_collapsed(self) -> bool:
        return self._collapsed

    def target_width(self) -> int:
        return COLLAPSED_WIDTH if self._collapsed else EXPANDED_WIDTH

    def current_index(self) -> int:
        return self._group.checkedId()

    def set_current_index(self, index: int) -> None:
        if 0 <= index < len(self._buttons) and index != self.current_index():
            self._buttons[index].setChecked(True)
            self.refresh_icons(self._icon_color, self._active_icon_color)
            self.current_changed.emit(index)

    def item_label(self, index: int) -> str:
        return t(self._items[index].label_key)

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            return
        start = self.width()
        self._collapsed = collapsed
        self.retranslate_ui()
        self._animation.stop()
        if animate and self.isVisible():
            self._animation.setStartValue(start)
            self._animation.setEndValue(self.target_width())
            self._animation.start()
        else:
            self.setFixedWidth(self.target_width())
        self.collapsed_changed.emit(collapsed)

    def refresh_icons(self, color: str, active_color: str | None = None) -> None:
        self._icon_color = color
        if active_color is not None:
            self._active_icon_color = active_color
        for button, item in zip(self._buttons, self._items):
            btn_color = self._active_icon_color if button.isChecked() else self._icon_color
            button.setIcon(glyph_icon(item.icon, btn_color, ICON_SIZE))
        toggle_icon = "chevron_right" if self._collapsed else "chevron_left"
        self._toggle_button.setIcon(glyph_icon(toggle_icon, self._icon_color, ICON_SIZE))

    def retranslate_ui(self) -> None:
        for button, item in zip(self._buttons, self._items):
            label = t(item.label_key)
            button.setText("" if self._collapsed else t_button(item.label_key))
            button.setToolTip(label if self._collapsed else "")
            button.setAccessibleName(label)
        self._toggle_button.setText("" if self._collapsed else t_button("sidebar.collapse"))
        self._toggle_button.setToolTip(t("sidebar.expand") if self._collapsed else t("sidebar.collapse_tip"))
        self._toggle_button.setAccessibleName(self._toggle_button.toolTip())
        self.refresh_icons(self._icon_color, self._active_icon_color)

    # ------------------------------------------------------------- internal
    def _make_button(self, name: str) -> QPushButton:
        button = QPushButton(self)
        button.setObjectName(f"Nav_{name}")
        button.setFixedHeight(BUTTON_HEIGHT)
        button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setFlat(True)
        return button

    def _on_clicked(self, index: int) -> None:
        self.refresh_icons(self._icon_color, self._active_icon_color)
        self.current_changed.emit(index)
