"""Màn hình giữ chỗ cho 4 tab nghiệp vụ — M6 sẽ thay bằng view thật (``MainWindow.set_view``)."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from gui.i18n import i18n, t, t_button
from gui.icons import glyph_pixmap

ICON_SIZE = 56
CONTENT_MAX_WIDTH = 600


class PlaceholderView(QWidget):
    def __init__(
        self,
        title_key: str,
        description_key: str,
        icon: str,
        action_key: str | None = None,
        on_action: Callable[[], object] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title_key = title_key
        self._description_key = description_key
        self._action_key = action_key
        self._icon = icon

        # Khối nội dung rộng tối đa 600px, căn giữa bằng 2 stretch (nhãn xuống dòng tính đúng chiều cao).
        content = QWidget(self)
        content.setMaximumWidth(CONTENT_MAX_WIDTH)
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        column = QVBoxLayout(content)
        column.setSpacing(10)
        self.icon_label = QLabel(content)
        self.title_label = QLabel(content)
        self.title_label.setObjectName("PlaceholderTitle")
        self.description_label = QLabel(content)
        self.description_label.setProperty("role", "muted")
        self.hint_label = QLabel(content)
        self.hint_label.setProperty("role", "hint")
        for label in (self.icon_label, self.title_label, self.description_label, self.hint_label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            column.addWidget(label)
        self.action_button: QPushButton | None = None
        if action_key:
            self.action_button = QPushButton(content)
            if on_action is not None:
                self.action_button.clicked.connect(on_action)
            column.addSpacing(8)
            column.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignHCenter)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(content, 4)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 32, 32, 32)
        layout.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(2)
        self.retranslate_ui()
        i18n.language_changed.connect(self.retranslate_ui)

    def refresh_icons(self, color: str) -> None:
        self.icon_label.setPixmap(glyph_pixmap(self._icon, color, ICON_SIZE))

    def retranslate_ui(self) -> None:
        self.title_label.setText(t(self._title_key))
        self.description_label.setText(t(self._description_key))
        self.hint_label.setText(t("placeholder.coming_soon"))
        if self.action_button is not None and self._action_key:
            self.action_button.setText(t_button(self._action_key))
