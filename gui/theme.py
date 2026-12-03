"""Design system: 2 bảng màu (Sáng mặc định — trung tính dịu mắt; Tối kiểu Antigravity),
bộ Semantic Color Tokens (Xanh ngọc · Vàng hổ phách · Đỏ san hô · Xanh dương thương hiệu),
1 bộ QSS duy nhất và cỡ chữ động 90%–140%.

Mọi màu nằm trong ``Palette``; widget chỉ dùng ``objectName`` / thuộc tính động (``role``, ``kind``, ``state``),
không tự đặt màu riêng → đổi theme tức thì cho toàn ứng dụng.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import weakref

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette, QWindow
from PySide6.QtWidgets import QApplication

from core.logger import get_logger
from core.paths import ASSETS_DIR
from gui.qss import QSS_TEMPLATE
from gui.win_titlebar import apply_window_titlebar, sync_app_titlebars

_log = get_logger(__name__)

THEME_LIGHT = "light"
THEME_DARK = "dark"
THEME_SYSTEM = "system"
THEMES: tuple[str, ...] = (THEME_LIGHT, THEME_DARK, THEME_SYSTEM)

FONT_SCALES: tuple[float, ...] = (0.9, 1.0, 1.1, 1.25, 1.4)
DEFAULT_FONT_SCALE = 1.0
BASE_POINT_SIZE = 10.0
UI_FONT_FAMILY = "Segoe UI"


@dataclass(frozen=True)
class Palette:
    bg: str
    surface: str
    surface_alt: str
    sidebar: str
    header: str
    header_text: str
    border: str
    grid: str
    hover: str
    text: str
    text_muted: str
    text_disabled: str
    accent: str
    accent_soft: str
    on_accent: str
    selection: str
    success: str
    success_bg: str
    warning: str
    warn_bg: str
    error: str
    error_bg: str
    neutral_fg: str
    neutral_bg: str
    scroll: str
    scroll_hover: str
    accent_text: str  # chữ/icon mang màu thương hiệu (đủ tương phản trên nền hiện hành)
    nav_active_bg: str
    nav_active_bar: str
    nav_active_fg: str
    sunday_bg: str  # nền cột Chủ nhật khớp bảng chấm công Excel gốc
    override_bg: str  # nền cột Ngày đi làm bù (tách biệt với Chủ nhật, Ngày lễ và Cảnh báo)


# Sáng — trung tính thanh lịch (slate), làm việc 8 tiếng không mỏi mắt.
LIGHT = Palette(
    bg="#F8FAFC", surface="#FFFFFF", surface_alt="#F9FAFB", sidebar="#F3F5F8",
    header="#F1F5F9", header_text="#475569",
    border="#E2E8F0", grid="#EDF1F5", hover="#E9EDF3", text="#0F172A", text_muted="#64748B",
    text_disabled="#A0AABA", accent="#2563EB", accent_soft="#E8F0FE", on_accent="#FFFFFF",
    selection="#DBEAFE",
    success="#15803D", success_bg="#F0FDF4",
    warning="#B45309", warn_bg="#FFFBEB",
    error="#BE123C", error_bg="#FFF1F2",
    neutral_fg="#334155", neutral_bg="#F1F5F9",
    scroll="#CBD2DC", scroll_hover="#AEB7C4",
    accent_text="#1D4ED8", nav_active_bg="#E8F0FE", nav_active_bar="#2563EB", nav_active_fg="#1D4ED8",
    sunday_bg="#D8E4BC", override_bg="#F3E8FF",
)

# Tối — than chì trong trẻo kiểu Antigravity (không ám xanh xám đục).
DARK = Palette(
    bg="#131418", surface="#17191E", surface_alt="#1B1E24", sidebar="#0F1014",
    header="#1F222A", header_text="#AEB4BF",
    border="#292D36", grid="#22252D", hover="#1D2027", text="#EAECEF", text_muted="#949BA8",
    text_disabled="#5B616E", accent="#3B82F6", accent_soft="#1E2538", on_accent="#FFFFFF",
    selection="#1E2A44",
    success="#34D399", success_bg="#1B2F2D",
    warning="#FBBF24", warn_bg="#322D1F",
    error="#FB7185", error_bg="#32242A",
    neutral_fg="#C9CED6", neutral_bg="#23262E",
    scroll="#343843", scroll_hover="#474C59",
    accent_text="#60A5FA", nav_active_bg="#1E2538", nav_active_bar="#3B82F6", nav_active_fg="#60A5FA",
    sunday_bg="#27311F", override_bg="#2A223B",
)


def badge_colors(palette: Palette, tone: str) -> tuple[str, str]:
    """Trả về cặp ``(màu_chữ, màu_nền)`` theo ngữ nghĩa cho Light/Dark hiện hành."""
    mapping = {
        "success": (palette.success, palette.success_bg),
        "warning": (palette.warning, palette.warn_bg),
        "error": (palette.error, palette.error_bg),
        "accent": (palette.accent, palette.accent_soft),
        "neutral": (palette.neutral_fg, palette.neutral_bg),
    }
    return mapping.get(tone, (palette.neutral_fg, palette.neutral_bg))


def dot_color(palette: Palette, tone: str) -> str:
    """Màu chấm tròn ``●`` trạng thái (chỉ chấm mang màu, chữ luôn trung tính)."""
    mapping = {
        "success": palette.success,
        "warning": palette.warning,
        "error": palette.error,
        "accent": palette.accent,
    }
    return mapping.get(tone, palette.text_muted)


def active_palette() -> Palette:
    """Bảng màu đang áp trên ``QApplication`` (tự nhận Light/Dark kể cả khi test tạo widget độc lập)."""
    app = QGuiApplication.instance()
    if isinstance(app, QGuiApplication):
        window_color = app.palette().color(QPalette.ColorRole.Window)
        if window_color.isValid() and window_color.lightness() < 128:
            return DARK
    return LIGHT


def normalize_scale(value: object) -> float:
    """Giá trị bất kỳ → mức cỡ chữ hợp lệ gần nhất trong ``FONT_SCALES``."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_FONT_SCALE
    return min(FONT_SCALES, key=lambda s: abs(s - number))


def step_scale(current: float, direction: int) -> float:
    """``direction`` +1/−1 → mức kế tiếp (dừng ở 90% / 140%); 0 → 100%."""
    if direction == 0:
        return DEFAULT_FONT_SCALE
    index = FONT_SCALES.index(normalize_scale(current)) + (1 if direction > 0 else -1)
    return FONT_SCALES[max(0, min(len(FONT_SCALES) - 1, index))]


def resolve_theme(name: str) -> str:
    """``system`` → ``dark``/``light`` theo Windows; tên lạ → ``light``."""
    if name == THEME_SYSTEM:
        try:
            scheme = QGuiApplication.styleHints().colorScheme()
            return THEME_DARK if scheme == Qt.ColorScheme.Dark else THEME_LIGHT
        except (AttributeError, RuntimeError):
            return THEME_LIGHT
    return name if name in (THEME_LIGHT, THEME_DARK) else THEME_LIGHT


def palette_for(name: str) -> Palette:
    return DARK if resolve_theme(name) == THEME_DARK else LIGHT


def build_stylesheet(palette: Palette, scale: float) -> str:
    base = BASE_POINT_SIZE * scale
    return QSS_TEMPLATE.substitute(
        asdict(palette),
        small_pt=f"{base * 0.9:.1f}",
        title_pt=f"{base * 1.1:.1f}",
        h1_pt=f"{base * 1.5:.1f}",
        asset_check=_asset_url("check.svg"),
        asset_down=_asset_url("chevron_down.svg"),
        asset_up=_asset_url("chevron_up.svg"),
    )


def _asset_url(name: str) -> str:
    """Đường dẫn file SVG trong ``gui/assets`` dạng QSS (dấu ``/``, có ngoặc kép vì có thể chứa khoảng trắng)."""
    return '"' + (ASSETS_DIR / name).as_posix() + '"'


def build_qpalette(p: Palette) -> QPalette:
    pal = QPalette()
    role = QPalette.ColorRole
    for color_role, value in (
        (role.Window, p.bg), (role.WindowText, p.text), (role.Base, p.surface),
        (role.AlternateBase, p.surface_alt), (role.Text, p.text), (role.Button, p.surface),
        (role.ButtonText, p.text), (role.Highlight, p.selection), (role.HighlightedText, p.text),
        (role.ToolTipBase, p.surface), (role.ToolTipText, p.text), (role.PlaceholderText, p.text_muted),
        (role.Link, p.accent), (role.Mid, p.border), (role.Midlight, p.grid),
    ):
        pal.setColor(color_role, QColor(value))
    for color_role in (role.Text, role.ButtonText, role.WindowText):
        pal.setColor(QPalette.ColorGroup.Disabled, color_role, QColor(p.text_disabled))
    return pal


class ThemeManager(QObject):
    """Áp theme + cỡ chữ cho toàn ``QApplication``; phát ``theme_changed`` để widget vẽ lại icon."""

    theme_changed = Signal()

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self._app = app
        self._theme = THEME_LIGHT
        self._scale = DEFAULT_FONT_SCALE
        self._applied_key: tuple[str, float] | None = None
        self._applied_scale: float | None = None
        self._titlebar_sync_queued = False
        self._bind_focus_listener()

    def _bind_focus_listener(self) -> None:
        active_ref = getattr(self._app, "_active_theme_mgr_ref", None)
        if callable(active_ref) and active_ref() is self:
            return
        prev_conn = getattr(self._app, "_titlebar_focus_conn", None)
        if prev_conn is not None:
            QObject.disconnect(prev_conn)
        weak_self = weakref.ref(self)

        def _relay(window: QWindow | None) -> None:
            mgr = weak_self()
            if mgr is not None:
                mgr._on_focus_window_changed(window)

        self._app._active_theme_mgr_ref = weak_self  # type: ignore[attr-defined]
        self._app._titlebar_focus_conn = self._app.focusWindowChanged.connect(_relay)  # type: ignore[attr-defined]

    @property
    def theme(self) -> str:
        return self._theme

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def is_dark(self) -> bool:
        return resolve_theme(self._theme) == THEME_DARK

    @property
    def palette(self) -> Palette:
        return palette_for(self._theme)

    def _on_focus_window_changed(self, window: QWindow | None) -> None:
        if window is not None:
            apply_window_titlebar(window, self.is_dark)

    def _queue_titlebar_sync(self) -> None:
        if not self._titlebar_sync_queued:
            self._titlebar_sync_queued = True
            QTimer.singleShot(0, self._sync_titlebars_deferred)

    def _sync_titlebars_deferred(self) -> None:
        self._titlebar_sync_queued = False
        active_ref = getattr(self._app, "_active_theme_mgr_ref", None)
        if callable(active_ref) and active_ref() is not self:
            return
        sync_app_titlebars(self._app, self.is_dark)

    def apply(self, theme: str | None = None, scale: float | None = None) -> None:
        self._bind_focus_listener()
        next_theme = (theme if theme in THEMES else THEME_LIGHT) if theme is not None else self._theme
        next_scale = normalize_scale(scale) if scale is not None else self._scale
        next_resolved = resolve_theme(next_theme)
        self._theme, self._scale = next_theme, next_scale
        next_key = (next_resolved, next_scale)
        if self._applied_key == next_key:
            return

        palette = DARK if next_resolved == THEME_DARK else LIGHT
        scale_changed = self._applied_scale != next_scale
        frozen = [w for w in self._app.topLevelWidgets() if w.isVisible() and w.updatesEnabled()]
        for w in frozen:
            w.setUpdatesEnabled(False)
        try:
            if self._app.styleSheet():
                self._app.setStyleSheet("")
            if scale_changed:
                font = QFont(UI_FONT_FAMILY)
                font.setPointSizeF(BASE_POINT_SIZE * next_scale)
                self._app.setFont(font)
                self._applied_scale = next_scale
            self._app.setPalette(build_qpalette(palette))
            self._app.setStyleSheet(build_stylesheet(palette, next_scale))
            if scale_changed:
                for w in self._app.allWidgets():
                    QCoreApplication.sendEvent(w, QEvent(QEvent.Type.ApplicationFontChange))
            self._applied_key = next_key
        finally:
            for w in frozen:
                w.setUpdatesEnabled(True)
                w.update()

        sync_app_titlebars(self._app, next_resolved == THEME_DARK)
        self._queue_titlebar_sync()
        _log.info("Áp giao diện theme=%s, cỡ chữ=%.0f%%", self._theme, self._scale * 100)
        self.theme_changed.emit()
