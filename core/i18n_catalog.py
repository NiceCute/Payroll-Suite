"""Danh mục chuỗi song ngữ VI/EN đọc từ ``i18n/<lang>.json`` (tầng core, KHÔNG phụ thuộc PySide6).

``gui/i18n.py`` bọc module này và đồng bộ ngôn ngữ đang chọn qua ``set_active_language()``, nhờ đó
báo cáo ``.xlsx`` và mọi thông điệp lỗi từ tầng ``core/`` / ``workflows/`` luôn hiển thị đúng ngôn ngữ
hiện hành mà không cần ``core/`` import ``gui/``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from core.paths import I18N_DIR

DEFAULT_LANG = "vi"
SUPPORTED_LANGS: tuple[str, ...] = ("vi", "en")
_ACTIVE_LANG: str = DEFAULT_LANG


def get_active_language() -> str:
    """Trả về mã ngôn ngữ đang hoạt động (``"vi"`` hoặc ``"en"``)."""
    return _ACTIVE_LANG


def set_active_language(lang: str) -> None:
    """Cập nhật ngôn ngữ mặc định cho ``tr()`` khi không truyền tham số ``lang``."""
    global _ACTIVE_LANG
    if lang in SUPPORTED_LANGS:
        _ACTIVE_LANG = lang


class _SafeParams(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


@lru_cache(maxsize=len(SUPPORTED_LANGS))
def load_catalog(lang: str = DEFAULT_LANG) -> dict[str, str]:
    path = I18N_DIR / f"{lang if lang in SUPPORTED_LANGS else DEFAULT_LANG}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def tr(key: str, /, lang: str | None = None, **params: Any) -> str:
    """Chuỗi đã dịch; mặc định theo ngôn ngữ đang chọn → thiếu bản dịch dùng tiếng Việt → trả lại chính khóa."""
    effective = _ACTIVE_LANG if lang is None else lang
    template = load_catalog(effective).get(key) or load_catalog(DEFAULT_LANG).get(key) or key
    try:
        return template.format_map(_SafeParams(params))
    except (ValueError, IndexError):
        return template
