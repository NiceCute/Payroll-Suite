"""Dịch giao diện VI/EN cho tầng GUI — bọc ``core/i18n_catalog.py`` và phát tín hiệu đổi ngôn ngữ.

Cách dùng trong widget::

    from gui.i18n import i18n, t
    label.setText(t("nav.bank"))
    i18n.language_changed.connect(self.retranslate_ui)

Ranh giới: đổi ngôn ngữ CHỈ đổi chữ trên giao diện, không bao giờ dịch dữ liệu kế toán trong file Excel.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from core.i18n_catalog import DEFAULT_LANG, SUPPORTED_LANGS, set_active_language, tr
from core.logger import get_logger

_log = get_logger(__name__)


class Translator(QObject):
    """Giữ ngôn ngữ hiện tại; ``language_changed`` phát mỗi khi người dùng đổi VI ↔ EN."""

    language_changed = Signal(str)

    def __init__(self, language: str = DEFAULT_LANG) -> None:
        super().__init__()
        self._language = language if language in SUPPORTED_LANGS else DEFAULT_LANG
        set_active_language(self._language)

    @property
    def language(self) -> str:
        return self._language

    def set_language(self, language: str) -> bool:
        """Đổi ngôn ngữ ngay lập tức. Trả về ``True`` nếu thực sự có thay đổi."""
        if language not in SUPPORTED_LANGS:
            _log.warning("Bỏ qua ngôn ngữ không hỗ trợ: %r", language)
            return False
        if language == self._language:
            set_active_language(self._language)
            return False
        self._language = language
        set_active_language(self._language)
        _log.info("Đổi ngôn ngữ giao diện → %s", language)
        self.language_changed.emit(language)
        return True

    def t(self, key: str, /, **kwargs: Any) -> str:
        return tr(key, self._language, **kwargs)


i18n = Translator()


def t(key: str, /, **kwargs: Any) -> str:
    """Chuỗi giao diện theo ngôn ngữ hiện tại (thiếu bản dịch → tiếng Việt → chính khóa)."""
    return i18n.t(key, **kwargs)


def t_button(key: str, /, **kwargs: Any) -> str:
    """Như ``t`` nhưng dành cho nút/tab/checkbox/groupbox: ``&`` → ``&&`` để Qt không biến thành phím tắt
    (tránh lỗi "Báo cáo & Sao lưu" hiển thị thành "Báo cáo _Sao lưu")."""
    return i18n.t(key, **kwargs).replace("&", "&&")


def current_language() -> str:
    return i18n.language


def set_language(language: str) -> bool:
    return i18n.set_language(language)
