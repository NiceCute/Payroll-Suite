"""Icon đơn sắc vẽ từ font hệ thống Windows (Segoe Fluent Icons / Segoe MDL2 Assets).

Icon được tô theo màu của theme hiện tại nên luôn hài hòa ở cả chế độ Sáng và Tối,
không cần đóng gói file ảnh. Thiếu font → trả về ``QIcon()`` rỗng (không làm sập ứng dụng).
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QPainter, QPixmap

ICON_FONT_CANDIDATES: tuple[str, ...] = ("Segoe Fluent Icons", "Segoe MDL2 Assets")

GLYPHS: dict[str, str] = {
    "menu": "\ue700",
    "bank": "\ue8c7",
    "timesheet": "\ue787",
    "master": "\ue716",
    "reports": "\ue9d2",
    "settings": "\ue713",
    "chevron_left": "\ue76b",
    "chevron_right": "\ue76c",
    "popout": "\ue8a7",
    "dock": "\ue73f",
    "close": "\ue711",
    "warning": "\ue7ba",
    "info": "\ue946",
    "success": "\ue930",
    "error": "\uea39",
    "folder": "\ue838",
    "help": "\ue897",
    "add": "\ue710",
    "delete": "\ue74d",
    "edit": "\ue70f",
    "calendar": "\ue787",
    "columns": "\ue8a9",
    "play": "\ue768",
    "save": "\ue74e",
    "refresh": "\ue72c",
    "chevron_down": "\ue70d",
    "chevron_up": "\ue70e",
    "reset": "\ue777",
    "sliders": "\ue9e9",
}


@lru_cache(maxsize=1)
def icon_font_family() -> str | None:
    families = set(QFontDatabase.families())
    for candidate in ICON_FONT_CANDIDATES:
        if candidate in families:
            return candidate
    return None


_CLEANUP_HOOK_ATTR = "_payrollsuite_icon_cache_hooked"


def _ensure_cache_cleanup(app: QGuiApplication | None) -> None:
    if isinstance(app, QGuiApplication) and not getattr(app, _CLEANUP_HOOK_ATTR, False):
        app.aboutToQuit.connect(clear_icon_cache)
        setattr(app, _CLEANUP_HOOK_ATTR, True)


def clear_icon_cache() -> None:
    """Xóa bộ nhớ đệm pixmap (tự gọi khi ``QApplication`` sắp thoát để giải phóng sạch tài nguyên Qt)."""
    _cached_glyph_pixmap.cache_clear()


@lru_cache(maxsize=256)
def _cached_glyph_pixmap(name: str, color: str, size: int, ratio_pct: int, family: str | None) -> QPixmap:
    glyph = GLYPHS.get(name)
    ratio = ratio_pct / 100.0
    pixmap = QPixmap(max(1, int(round(size * ratio))), max(1, int(round(size * ratio))))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    if family is None or glyph is None:
        return pixmap
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = QFont(family)
        font.setPixelSize(max(8, int(size * 0.8)))
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, glyph)
    finally:
        painter.end()
    return pixmap


def glyph_pixmap(name: str, color: str, size: int = 20) -> QPixmap:
    """Vẽ 1 glyph thành ``QPixmap`` vuông ``size`` px có bộ nhớ đệm (đã tính màn hình HiDPI)."""
    app = QGuiApplication.instance()
    _ensure_cache_cleanup(app if isinstance(app, QGuiApplication) else None)
    ratio = app.devicePixelRatio() if isinstance(app, QGuiApplication) else 1.0
    return _cached_glyph_pixmap(name, color, size, max(50, round(ratio * 100)), icon_font_family())


def glyph_icon(name: str, color: str, size: int = 20) -> QIcon:
    if icon_font_family() is None:
        return QIcon()
    return QIcon(glyph_pixmap(name, color, size))
