"""Bố cục "Bảng dữ liệu | Ngăn ngoại lệ" bằng ``QSplitter``: thu gọn thành badge hoặc tách cửa sổ (Pop-out)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QDialog, QSplitter, QVBoxLayout, QWidget

from gui.i18n import i18n, t
from gui.widgets.exception_drawer import BADGE_WIDTH, ExceptionDrawer

DEFAULT_DRAWER_WIDTH = 450
MIN_DRAWER_WIDTH = 340
MAX_WIDGET_SIZE = 16777215


class DrawerWindow(QDialog):
    """Cửa sổ rời (không modal) chứa ngăn ngoại lệ — đóng cửa sổ = gắn lại vào màn hình chính."""

    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setModal(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.resize(620, 680)
        self.retranslate_ui()
        i18n.language_changed.connect(self.retranslate_ui)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("drawer.window_title"))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 — API Qt
        self.closed.emit()
        super().closeEvent(event)


class ExceptionSplitView(QSplitter):
    """``content`` (thường là ``AccountingTable``) bên trái, ``ExceptionDrawer`` bên phải."""

    def __init__(self, content: QWidget, drawer: ExceptionDrawer, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(1)
        self._content = content
        self._drawer = drawer
        self._drawer_width = DEFAULT_DRAWER_WIDTH
        self._window: DrawerWindow | None = None
        self._sized_once = False
        self.addWidget(content)
        self.addWidget(drawer)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 0)
        drawer.setMinimumWidth(MIN_DRAWER_WIDTH)
        drawer.collapsed_changed.connect(self._on_collapsed)
        drawer.popout_requested.connect(self._on_popout_requested)

    @property
    def drawer(self) -> ExceptionDrawer:
        return self._drawer

    def is_popped(self) -> bool:
        return self._window is not None

    def showEvent(self, event) -> None:  # noqa: N802 — API Qt
        super().showEvent(event)
        if not self._sized_once:
            self._sized_once = True
            self._resize_drawer(self._drawer_width)

    # ---------------------------------------------------------------- pop-out
    def pop_out(self) -> None:
        if self._window is not None:
            return
        if self._drawer.is_collapsed():
            self._drawer.set_collapsed(False)
        if self.indexOf(self._drawer) >= 0 and self.sizes()[-1] > BADGE_WIDTH:
            self._drawer_width = self.sizes()[-1]
        window = DrawerWindow(self.window())
        window.layout().addWidget(self._drawer)
        self._drawer.set_popped(True)
        window.closed.connect(self.dock)
        self._window = window
        window.show()

    def dock(self) -> None:
        window = self._window
        if window is None:
            return
        self._window = None
        self.insertWidget(1, self._drawer)
        self._drawer.set_popped(False)
        self._drawer.show()
        window.close()
        window.deleteLater()
        self._resize_drawer(self._drawer_width)

    # --------------------------------------------------------------- internal
    def _on_popout_requested(self, popped: bool) -> None:
        if popped:
            self.pop_out()
        else:
            self.dock()

    def _on_collapsed(self, collapsed: bool) -> None:
        if collapsed:
            current = self.sizes()[-1] if self.count() > 1 else 0
            if current > BADGE_WIDTH:
                self._drawer_width = current
            self._drawer.setMinimumWidth(BADGE_WIDTH)
            self._drawer.setMaximumWidth(BADGE_WIDTH)
            self._resize_drawer(BADGE_WIDTH)
        else:
            self._drawer.setMaximumWidth(MAX_WIDGET_SIZE)
            self._drawer.setMinimumWidth(MIN_DRAWER_WIDTH)
            self._resize_drawer(self._drawer_width)

    def _resize_drawer(self, width: int) -> None:
        if self.count() < 2:
            return
        total = sum(self.sizes()) or self.width()
        self.setSizes([max(0, total - width), width])
