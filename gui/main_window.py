"""Cửa sổ chính PayrollSuite: Top Toolbar 44px + Sidebar thu gọn + 4 view + Footer 1 dòng + Khóa bận toàn cục.

KHÔNG có panel log. Phản hồi người dùng qua: dòng trạng thái, thanh tiến trình, toast, hộp thoại lỗi.
"""

from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar,
    QSizePolicy, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from core.logger import get_logger
from core.paths import LOG_DIR
from core.settings_store import SettingsStore
from gui.dialogs.settings_dialog import MIN_RETENTION_DAYS, SETTINGS_KEYS, SettingsDialog
from gui.formatting import TablePreferences, preferences_from_settings
from gui.i18n import i18n, t
from gui.icons import glyph_icon
from gui.theme import ThemeManager, step_scale
from gui.views.placeholder_view import PlaceholderView
from gui.widgets.sidebar import NAV_ITEMS, Sidebar
from gui.widgets.toast import Toast, open_folder, show_error_dialog, show_toast

_log = get_logger(__name__)

TOOLBAR_HEIGHT = 44
FOOTER_HEIGHT = 32
FOOTER_LEFT_MARGIN = 14
STATUS_DOT_SIZE = 6
TOOL_ICON_SIZE = 18
LANGUAGES: tuple[str, ...] = ("vi", "en")
PLACEHOLDER_SPECS: tuple[tuple[str, str | None], ...] = (
    ("placeholder.bank.desc", None),
    ("placeholder.timesheet.desc", None),
    ("placeholder.master.desc", None),
    ("placeholder.reports.desc", "reports.open_log_folder"),
)


class MainWindow(QMainWindow):
    preferences_changed = Signal(object)  # TablePreferences
    busy_changed = Signal(bool)  # Khóa bận toàn cục đa tab (A-09)

    def __init__(self, settings: SettingsStore | None = None, theme: ThemeManager | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = QApplication.instance()
        assert isinstance(app, QApplication), "Cần khởi tạo QApplication trước MainWindow"
        self._settings = settings or SettingsStore()
        self._theme = theme or ThemeManager(app)
        self._status_is_ready = True
        self._busy_owner: object | None = None
        self._shortcuts: list[QShortcut] = []
        i18n.set_language(str(self._settings.get("ui.language", "vi")))

        root = QWidget(self)
        root.setObjectName("AppRoot")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_topbar())
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.sidebar = Sidebar(collapsed=bool(self._settings.get("ui.sidebar_collapsed", False)), parent=root)
        self.stack = QStackedWidget(root)
        body.addWidget(self.sidebar)
        body.addWidget(self.stack, 1)
        layout.addLayout(body, 1)
        layout.addWidget(self._build_footer())
        self.setCentralWidget(root)

        self.views: list[QWidget] = []
        for item, (description_key, action_key) in zip(NAV_ITEMS, PLACEHOLDER_SPECS):
            view = PlaceholderView(
                item.label_key, description_key, item.icon, action_key,
                self.open_log_folder if action_key else None, self.stack,
            )
            self.views.append(view)
            self.stack.addWidget(view)

        self._install_shortcuts()
        self.sidebar.current_changed.connect(self._on_tab_changed)
        self.sidebar.collapsed_changed.connect(self._on_sidebar_collapsed)
        i18n.language_changed.connect(self.retranslate_ui)
        self._theme.theme_changed.connect(self._refresh_icons)
        self._theme.apply(str(self._settings.get("ui.theme", "light")), self._settings.get("ui.font_scale", 1.0))
        self.retranslate_ui()
        self.setMinimumSize(960, 600)
        self.resize(1280, 800)
        _log.info("Khởi tạo cửa sổ chính (ngôn ngữ=%s)", i18n.language)

    def _build_topbar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("TopBar")
        bar.setFixedHeight(TOOLBAR_HEIGHT)
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 0, 12, 0)
        row.setSpacing(8)
        self.toggle_button = QToolButton(bar)
        self.toggle_button.setIconSize(QSize(TOOL_ICON_SIZE, TOOL_ICON_SIZE))
        self.toggle_button.clicked.connect(self.toggle_sidebar)
        self.app_name_label = QLabel(bar)
        self.app_name_label.setObjectName("AppName")
        divider = QFrame(bar)
        divider.setObjectName("TopBarDivider")
        divider.setFixedSize(1, 20)
        self.title_label = QLabel(bar)
        self.title_label.setObjectName("ToolbarTitle")
        row.addWidget(self.toggle_button)
        row.addWidget(self.app_name_label)
        row.addWidget(divider)
        row.addWidget(self.title_label)
        row.addStretch(1)

        switch = QFrame(bar)
        switch.setObjectName("LangSwitch")
        switch.setFixedHeight(30)
        switch_row = QHBoxLayout(switch)
        switch_row.setContentsMargins(2, 2, 2, 2)
        switch_row.setSpacing(2)
        self._lang_group = QButtonGroup(self)
        self.lang_buttons: dict[str, QToolButton] = {}
        for code in LANGUAGES:
            button = QToolButton(switch)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, c=code: self.set_language(c))
            self._lang_group.addButton(button)
            self.lang_buttons[code] = button
            switch_row.addWidget(button)
        row.addWidget(switch)

        self.settings_button = QToolButton(bar)
        self.settings_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.settings_button.setIconSize(QSize(TOOL_ICON_SIZE, TOOL_ICON_SIZE))
        self.settings_button.clicked.connect(self.open_settings)
        row.addWidget(self.settings_button)
        return bar

    def _build_footer(self) -> QFrame:
        footer = QFrame(self)
        footer.setObjectName("Footer")
        footer.setFixedHeight(FOOTER_HEIGHT)
        row = QHBoxLayout(footer)
        row.setContentsMargins(FOOTER_LEFT_MARGIN, 0, 12, 0)
        row.setSpacing(8)
        self.status_dot = QFrame(footer)
        self.status_dot.setObjectName("StatusDot")
        self.status_dot.setFixedSize(STATUS_DOT_SIZE, STATUS_DOT_SIZE)
        self.status_dot.setProperty("state", "ready")
        self.status_label = QLabel(footer)
        self.status_label.setObjectName("StatusBadge")
        self.status_label.setProperty("state", "ready")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.progress = QProgressBar(footer)
        self.progress.setFixedWidth(180)
        self.progress.setTextVisible(False)
        self.progress.hide()
        row.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.status_label)
        row.addStretch(1)
        row.addWidget(self.progress)
        return footer

    def _install_shortcuts(self) -> None:
        for sequence, slot in (
            ("Ctrl+B", self.toggle_sidebar),
            ("Ctrl++", lambda: self.change_font_scale(1)),
            ("Ctrl+=", lambda: self.change_font_scale(1)),
            ("Ctrl+-", lambda: self.change_font_scale(-1)),
            ("Ctrl+0", lambda: self.change_font_scale(0)),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(slot)
            self._shortcuts.append(shortcut)

    def is_busy(self) -> bool: return self._busy_owner is not None
    def toggle_sidebar(self) -> None: self.sidebar.toggle()
    def current_settings_values(self) -> dict[str, Any]: return {key: self._settings.get(key) for key in SETTINGS_KEYS}
    def table_preferences(self) -> TablePreferences: return preferences_from_settings(self._settings.get)
    def setting_value(self, key: str, default: Any = None) -> Any: return self._settings.get(key, default)
    def hide_progress(self) -> None: self.progress.hide()
    def show_toast(self, message: str, kind: str = "success") -> Toast: return show_toast(self, message, kind)
    def show_error(self, cause: str, guidance: str) -> int: return show_error_dialog(self, cause, guidance)

    def try_acquire_busy(self, owner: object) -> bool:
        if self._busy_owner is not None and self._busy_owner is not owner:
            return False
        changed = self._busy_owner is None
        self._busy_owner = owner
        if changed:
            self.busy_changed.emit(True)
        return True

    def release_busy(self, owner: object) -> None:
        if self._busy_owner is owner:
            self._busy_owner = None
            self.busy_changed.emit(False)

    def change_font_scale(self, direction: int) -> None:
        scale = step_scale(self._theme.scale, direction)
        if scale != self._theme.scale:
            self._theme.apply(scale=scale)
            self._settings.set("ui.font_scale", scale)
            self._save_settings()
        self.set_status(t("status.font_scale", percent=round(scale * 100)))

    def set_language(self, language: str) -> None:
        if i18n.set_language(language):
            self._settings.set("ui.language", language)
            self._save_settings()
            self.set_status(t("status.language"))
        self._sync_language_buttons()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.current_settings_values(), self)
        values = dialog.values() if dialog.exec() == QDialog.DialogCode.Accepted else None
        dialog.setParent(None)
        dialog.deleteLater()
        QApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)
        if values is not None and self.apply_settings(values):
            self.show_toast(t("settings.saved"))

    def open_log_folder(self) -> None:
        if not open_folder(LOG_DIR):
            self.show_toast(t("error.open_folder_failed", path=str(LOG_DIR)), "error")

    def apply_settings(self, values: Mapping[str, Any]) -> bool:
        old_prefs, old_scale = self.table_preferences(), self._theme.scale
        old_retention = self._settings.get("accounting.backup_retention_days", 30)
        for key in SETTINGS_KEYS:
            if key in values:
                self._settings.set(key, values[key])
        raw_ret = self._settings.get("accounting.backup_retention_days", 30)
        try:
            retention = 30 if isinstance(raw_ret, bool) else int(raw_ret or 0)
        except (TypeError, ValueError):
            retention = 30
        self._settings.set("accounting.backup_retention_days", max(MIN_RETENTION_DAYS, retention))
        separator = self._settings.get("accounting.thousand_separator", ".")
        self._settings.set("accounting.decimal_separator", "." if separator == "," else ",")
        saved = self._save_settings()
        self._theme.apply(str(self._settings.get("ui.theme", "light")), self._settings.get("ui.font_scale", 1.0))
        i18n.set_language(str(self._settings.get("ui.language", "vi")))
        self._sync_language_buttons()
        new_prefs = self.table_preferences()
        ret_changed = self._settings.get("accounting.backup_retention_days", 30) != old_retention
        if new_prefs != old_prefs or self._theme.scale != old_scale or ret_changed:
            self.preferences_changed.emit(new_prefs)
        return saved

    def set_view(self, index: int, widget: QWidget) -> None:
        old = self.views[index]
        self.stack.insertWidget(index, widget)
        self.stack.removeWidget(old)
        old.deleteLater()
        self.views[index] = widget
        self.stack.setCurrentIndex(self.sidebar.current_index())
        self._refresh_icons()

    def set_status(self, text: str) -> None:
        self._status_is_ready = False
        self.status_label.setText(text)
        self._set_status_state("info")

    def set_ready(self) -> None:
        self._status_is_ready = True
        self.status_label.setText(t("status.ready"))
        self._set_status_state("ready")

    def _set_status_state(self, state: str) -> None:
        for widget in (self.status_dot, self.status_label):
            if widget.property("state") != state:
                widget.setProperty("state", state)
                style = widget.style()
                style.unpolish(widget)
                style.polish(widget)

    def show_progress(self, value: int | None = None, maximum: int = 100) -> None:
        if value is None:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, max(1, maximum))
            self.progress.setValue(max(0, min(value, maximum)))
        self.progress.show()

    def _save_settings(self) -> bool:
        try:
            self._settings.save()
        except OSError as exc:
            _log.error("Không lưu được settings.json: %s", exc)
            self.show_toast(t("settings.save_failed", error=exc), "error")
            return False
        return True

    def _on_tab_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.title_label.setText(self.sidebar.item_label(index))

    def _on_sidebar_collapsed(self, collapsed: bool) -> None:
        self._settings.set("ui.sidebar_collapsed", collapsed)
        self._save_settings()

    def _sync_language_buttons(self) -> None:
        for code, button in self.lang_buttons.items():
            button.setChecked(code == i18n.language)

    def _refresh_icons(self) -> None:
        palette = self._theme.palette
        self.toggle_button.setIcon(glyph_icon("menu", palette.text_muted, TOOL_ICON_SIZE))
        self.settings_button.setIcon(glyph_icon("settings", palette.text_muted, TOOL_ICON_SIZE))
        self.sidebar.refresh_icons(palette.text_muted, palette.nav_active_fg)
        for view in self.views:
            refresh = getattr(view, "refresh_icons", None)
            if callable(refresh):
                refresh(palette.text_disabled)

    def retranslate_ui(self, *_args: object) -> None:
        self.setWindowTitle(t("app.window_title"))
        self.app_name_label.setText(t("app.name"))
        self.title_label.setText(self.sidebar.item_label(max(0, self.sidebar.current_index())))
        self.toggle_button.setToolTip(t("toolbar.toggle_sidebar"))
        for code, button in self.lang_buttons.items():
            button.setText(t(f"toolbar.lang_{code}"))
            button.setToolTip(t(f"toolbar.lang_{code}_tip"))
        self._sync_language_buttons()
        self.settings_button.setText(t("toolbar.settings"))
        self.settings_button.setToolTip(t("toolbar.settings_tip"))
        if self._status_is_ready:
            self.status_label.setText(t("status.ready"))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 — API Qt
        if self.is_busy() or any(
            callable(getattr(v, "has_running_task", None)) and v.has_running_task() for v in self.views
        ):
            QMessageBox.information(self, t("worker.busy_close_title"), t("worker.busy_close_text"))
            event.ignore()
            return
        self._save_settings()
        _log.info("Đóng cửa sổ chính")
        super().closeEvent(event)
