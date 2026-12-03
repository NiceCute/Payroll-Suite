"""Chặn con lăn chuột tự đổi giá trị trên QComboBox / QAbstractSpinBox và chuyển tiếp cuộn lên vùng cuộn cha.

Thiết kế hiệu năng cao (M8F): KHÔNG gắn eventFilter toàn cục lên ``QApplication`` (tránh hàng chục nghìn callback
C++ <-> Python cho sự kiện Paint/Polish/MouseMove). Thay vào đó dùng 1 instance ``NoWheelGuard`` dùng chung và gắn
trực tiếp lên đúng các widget ``QComboBox`` / ``QAbstractSpinBox``.
"""

from __future__ import annotations

from typing import TypeVar

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QWidget

_GUARD_ATTR = "_payrollsuite_wheel_guard"
_GUARDED_PROP = "_payrollsuite_wheel_guarded"
_BLOCKED_TYPES = (QComboBox, QAbstractSpinBox)
_WidgetT = TypeVar("_WidgetT", bound=QWidget)


def _nearest_scroll_area(widget: QWidget) -> QAbstractScrollArea | None:
    """Tìm vùng cuộn cha gần nhất (vd: QTableWidget của ngăn Ngoại lệ hoặc QScrollArea)."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            return parent
        parent = parent.parentWidget()
    return None


def _clone_wheel_event(event: QWheelEvent, source: QWidget, target: QWidget) -> QWheelEvent:
    """Sao chép sự kiện lăn chuột sang tọa độ cục bộ của vùng cuộn cha."""
    pos = QPointF(source.mapTo(target, event.position().toPoint()))
    return QWheelEvent(
        pos,
        event.globalPosition(),
        event.pixelDelta(),
        event.angleDelta(),
        event.buttons(),
        event.modifiers(),
        event.phase(),
        event.inverted(),
        event.source(),
    )


class NoWheelGuard(QObject):
    """Bộ lọc sự kiện gắn trực tiếp lên từng QComboBox/QAbstractSpinBox để chặn lăn chuột đổi nhầm giá trị."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._forwarding = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 — API Qt
        if self._forwarding or event.type() != QEvent.Type.Wheel:
            return False
        if not isinstance(watched, _BLOCKED_TYPES) or not isinstance(event, QWheelEvent):
            return False
        event.ignore()
        area = _nearest_scroll_area(watched)
        if area is not None:
            target = area.viewport() or area
            forwarded = _clone_wheel_event(event, watched, target)
            self._forwarding = True
            try:
                QCoreApplication.sendEvent(target, forwarded)
            finally:
                self._forwarding = False
            if event.spontaneous() and forwarded.isAccepted():
                event.accept()
        return True


def shared_wheel_guard(app: QApplication | None = None) -> NoWheelGuard:
    """Trả về instance ``NoWheelGuard`` dùng chung (gắn sở hữu vào ``QApplication``, KHÔNG installEventFilter lên app)."""
    target = app if isinstance(app, QApplication) else QApplication.instance()
    if isinstance(target, QApplication):
        existing = getattr(target, _GUARD_ATTR, None)
        if isinstance(existing, NoWheelGuard):
            return existing
        guard = NoWheelGuard(target)
        setattr(target, _GUARD_ATTR, guard)
        return guard
    return NoWheelGuard()


def guard_wheel(widget: _WidgetT) -> _WidgetT:
    """Gắn ``NoWheelGuard`` dùng chung trực tiếp lên 1 ``QComboBox`` / ``QAbstractSpinBox`` (chống gắn trùng)."""
    if isinstance(widget, _BLOCKED_TYPES) and not widget.property(_GUARDED_PROP):
        widget.installEventFilter(shared_wheel_guard())
        widget.setProperty(_GUARDED_PROP, True)
    return widget


def guard_wheel_tree(root: QWidget) -> int:
    """Gắn ``NoWheelGuard`` cho ``root`` (nếu phù hợp) và mọi ``QComboBox`` / ``QAbstractSpinBox`` con bên trong."""
    count = 0
    if isinstance(root, _BLOCKED_TYPES):
        guard_wheel(root)
        count += 1
    for cls in _BLOCKED_TYPES:
        for child in root.findChildren(cls):
            guard_wheel(child)
            count += 1
    return count


def install_wheel_guard(target: QApplication | QWidget) -> NoWheelGuard:
    """Alias tương thích: gắn bảo vệ theo cây widget (KHÔNG bao giờ gọi ``app.installEventFilter``)."""
    if isinstance(target, QApplication):
        guard = shared_wheel_guard(target)
        for window in target.topLevelWidgets():
            guard_wheel_tree(window)
        return guard
    guard_wheel_tree(target)
    return shared_wheel_guard()
