"""Phản hồi người dùng KHÔNG cần panel log: Toast tự ẩn + Hộp thoại lỗi thân thiện có nút "Mở thư mục Log".

Luật UI: tuyệt đối không có ô hiển thị log trên giao diện — log chỉ nằm trong ``data/logs/``.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from core.logger import get_logger
from core.paths import LOG_DIR
from gui.i18n import t
from gui.icons import glyph_icon, glyph_pixmap

_log = get_logger(__name__)

TOAST_DURATION_MS = 4000
FADE_MS = 220
TOAST_MARGIN = 16
TOAST_BOTTOM_OFFSET = 48
TOAST_KINDS: tuple[str, ...] = ("success", "info", "warning", "error")
_KIND_COLORS = {"success": "#2E7D4F", "info": "#2B66D9", "warning": "#A86A00", "error": "#C0392B"}


def open_folder(path: Path) -> bool:
    """Mở thư mục bằng File Explorer (tạo thư mục nếu chưa có)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _log.error("Không tạo được thư mục %s: %s", path, exc)
        return False
    ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    if not ok:
        _log.error("Không mở được thư mục %s", path)
    return bool(ok)


class Toast(QFrame):
    """Thông báo nổi góc dưới-phải, tự mờ dần và biến mất sau ``duration_ms``."""

    def __init__(self, parent: QWidget, message: str, kind: str = "success", duration_ms: int = TOAST_DURATION_MS) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setProperty("kind", kind if kind in TOAST_KINDS else "info")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 8, 10)
        layout.setSpacing(10)
        icon = QLabel(self)
        icon.setPixmap(glyph_pixmap(str(self.property("kind")), _KIND_COLORS[str(self.property("kind"))], 18))
        self.message_label = QLabel(message, self)
        self.message_label.setWordWrap(True)
        self.message_label.setMaximumWidth(380)
        close = QToolButton(self)
        close.setToolTip(t("common.close"))
        close.setIcon(glyph_icon("close", self.palette().placeholderText().color().name(), 12))
        close.clicked.connect(self.dismiss)
        layout.addWidget(icon)
        layout.addWidget(self.message_label, 1)
        layout.addWidget(close)

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(1.0)
        self.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade.setDuration(FADE_MS)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.finished.connect(self.close)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self.timer.start(max(500, duration_ms))

    def dismiss(self) -> None:
        if self._fade.state() != QPropertyAnimation.State.Running:
            self.timer.stop()
            self._fade.start()

    def place(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        x = parent.width() - self.width() - TOAST_MARGIN
        y = parent.height() - self.height() - TOAST_BOTTOM_OFFSET
        self.move(max(TOAST_MARGIN, x), max(TOAST_MARGIN, y))


def show_toast(parent: QWidget, message: str, kind: str = "success", duration_ms: int = TOAST_DURATION_MS) -> Toast:
    """Hiện toast trên cửa sổ chứa ``parent`` (toast cũ đóng ngay để không chồng chéo)."""
    host = parent.window()
    for old in host.findChildren(Toast):
        old.close()
    toast = Toast(host, message, kind, duration_ms)
    toast.place()
    toast.show()
    toast.raise_()
    return toast


class ErrorDialog(QDialog):
    """Hộp thoại lỗi 2 phần: Nguyên nhân dễ hiểu + Cách xử lý, kèm nút "Mở thư mục Log"."""

    def __init__(self, cause: str, guidance: str, parent: QWidget | None = None, log_dir: Path = LOG_DIR) -> None:
        super().__init__(parent)
        self._log_dir = log_dir
        self.setWindowTitle(t("error.title"))
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 14)
        layout.setSpacing(12)
        card = QFrame(self)
        card.setObjectName("ErrorCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        header = QHBoxLayout()
        icon = QLabel(card)
        icon.setPixmap(glyph_pixmap("error", _KIND_COLORS["error"], 28))
        title = QLabel(t("error.title"), card)
        title.setObjectName("DrawerTitle")
        header.addWidget(icon)
        header.addWidget(title, 1)
        card_layout.addLayout(header)
        for heading_key, body in (("error.cause", cause), ("error.guidance", guidance)):
            heading = QLabel(t(heading_key), card)
            heading.setProperty("role", "section")
            text = QLabel(body, card)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            card_layout.addWidget(heading)
            card_layout.addWidget(text)
        layout.addWidget(card)
        buttons = QHBoxLayout()
        self.open_log_button = QPushButton(t("error.open_log"), self)
        self.open_log_button.clicked.connect(self.open_log_folder)
        close_button = QPushButton(t("common.close"), self)
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)
        buttons.addWidget(self.open_log_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

    def open_log_folder(self) -> bool:
        return open_folder(self._log_dir)


def show_error_dialog(parent: QWidget | None, cause: str, guidance: str) -> int:
    _log.warning("Hiển thị hộp thoại lỗi: %s", cause)
    return ErrorDialog(cause, guidance, parent).exec()
