"""Lưu/đọc cài đặt toàn cục ``data/settings.json`` (UTF-8, ghi nguyên tử, kẹp kiểu an toàn A-28).

- File hỏng → đổi tên thành ``settings.corrupt_YYYYMMDD_HHMMSS.json`` để giữ bằng chứng, dùng mặc định.
- Giá trị bị sửa tay sai kiểu (VD ``backup_retention_days: "abc"`` hay ``-5``) được kẹp về giá trị an toàn.
- Ghi qua file tạm + ``os.replace`` để không bao giờ để lại file cài đặt ghi dở.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from core.logger import get_logger
from core.paths import SETTINGS_PATH

_log = get_logger(__name__)

SETTINGS_SCHEMA_VERSION = 1
MIN_BACKUP_RETENTION_DAYS = 7
MAX_BACKUP_RETENTION_DAYS = 365
_VALID_LANGUAGES = ("vi", "en")
_VALID_THEMES = ("light", "dark", "system")
_VALID_DENSITIES = ("compact", "comfortable")
_VALID_FONT_SCALES = (0.9, 1.0, 1.1, 1.25, 1.4)
_VALID_SEPARATORS = (".", ",")
_VALID_NEGATIVES = ("parentheses", "minus")
_VALID_ZEROS = ("dash", "zero")

DEFAULT_SETTINGS: dict[str, Any] = {
    "schema_version": SETTINGS_SCHEMA_VERSION,
    "ui": {
        "language": "vi",
        "theme": "light",
        "sidebar_collapsed": False,
        "font_scale": 1.0,
        "row_density": "compact",
        "zebra_rows": True,
    },
    "accounting": {
        "thousand_separator": ".",
        "decimal_separator": ",",
        "negative_style": "parentheses",
        "zero_display": "dash",
        "vni_preview": True,
        "freeze_columns": True,
        "confirm_before_execute": True,
        "auto_open_output": False,
        "backup_retention_days": 30,
    },
    "workflows": {},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Gộp đệ quy: giá trị người dùng ghi đè mặc định, khóa mới của mặc định được bổ sung."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _clamp_bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _clamp_choice(value: Any, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _clamp_font_scale(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 1.0
    num = float(value)
    return min(_VALID_FONT_SCALES, key=lambda s: abs(s - num))


def _clamp_retention(value: Any, default: int = 30) -> int:
    if isinstance(value, bool):
        return max(MIN_BACKUP_RETENTION_DAYS, default)
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(MIN_BACKUP_RETENTION_DAYS, min(MAX_BACKUP_RETENTION_DAYS, parsed))


def _sanitize_settings(merged: dict[str, Any]) -> dict[str, Any]:
    """Kẹp kiểu dữ liệu và biên an toàn cho toàn bộ cây cài đặt (chống sửa tay sai kiểu)."""
    defaults = DEFAULT_SETTINGS
    ui_def, acc_def = defaults["ui"], defaults["accounting"]
    ui = merged.get("ui") if isinstance(merged.get("ui"), dict) else {}
    acc = merged.get("accounting") if isinstance(merged.get("accounting"), dict) else {}
    wf = merged.get("workflows") if isinstance(merged.get("workflows"), dict) else {}

    schema_ver = merged.get("schema_version")
    merged["schema_version"] = (
        schema_ver if isinstance(schema_ver, int) and not isinstance(schema_ver, bool) else SETTINGS_SCHEMA_VERSION
    )
    merged["ui"] = {
        **ui,
        "language": _clamp_choice(ui.get("language"), _VALID_LANGUAGES, ui_def["language"]),
        "theme": _clamp_choice(ui.get("theme"), _VALID_THEMES, ui_def["theme"]),
        "sidebar_collapsed": _clamp_bool(ui.get("sidebar_collapsed"), ui_def["sidebar_collapsed"]),
        "font_scale": _clamp_font_scale(ui.get("font_scale")),
        "row_density": _clamp_choice(ui.get("row_density"), _VALID_DENSITIES, ui_def["row_density"]),
        "zebra_rows": _clamp_bool(ui.get("zebra_rows"), ui_def["zebra_rows"]),
    }
    sep = _clamp_choice(acc.get("thousand_separator"), _VALID_SEPARATORS, acc_def["thousand_separator"])
    merged["accounting"] = {
        **acc,
        "thousand_separator": sep,
        "decimal_separator": "." if sep == "," else ",",
        "negative_style": _clamp_choice(acc.get("negative_style"), _VALID_NEGATIVES, acc_def["negative_style"]),
        "zero_display": _clamp_choice(acc.get("zero_display"), _VALID_ZEROS, acc_def["zero_display"]),
        "vni_preview": _clamp_bool(acc.get("vni_preview"), acc_def["vni_preview"]),
        "freeze_columns": _clamp_bool(acc.get("freeze_columns"), acc_def["freeze_columns"]),
        "confirm_before_execute": _clamp_bool(acc.get("confirm_before_execute"), acc_def["confirm_before_execute"]),
        "auto_open_output": _clamp_bool(acc.get("auto_open_output"), acc_def["auto_open_output"]),
        "backup_retention_days": _clamp_retention(acc.get("backup_retention_days"), acc_def["backup_retention_days"]),
    }
    merged["workflows"] = wf
    return merged


class SettingsStore:
    """Kho cài đặt JSON với truy cập theo khóa chấm (``"ui.language"``)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else SETTINGS_PATH
        self._data: dict[str, Any] = self.load()

    @property
    def data(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return copy.deepcopy(DEFAULT_SETTINGS)
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("settings.json không phải đối tượng JSON")
        except (OSError, ValueError) as exc:
            self._quarantine_corrupt_file(exc)
            return copy.deepcopy(DEFAULT_SETTINGS)
        return _sanitize_settings(_deep_merge(DEFAULT_SETTINGS, loaded))

    def _quarantine_corrupt_file(self, exc: Exception) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        quarantine = self.path.with_name(f"{self.path.stem}.corrupt_{stamp}{self.path.suffix}")
        try:
            os.replace(self.path, quarantine)
            _log.warning("settings.json hỏng (%s) — đã chuyển sang %s, dùng mặc định", exc, quarantine.name)
        except OSError as move_exc:
            _log.error("settings.json hỏng và không thể cách ly: %s / %s", exc, move_exc)

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        _log.info("Đã lưu cài đặt: %s", self.path.name)
        return self.path

    def get(self, dotted_key: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted_key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return copy.deepcopy(node)

    def set(self, dotted_key: str, value: Any) -> None:
        parts = dotted_key.split(".")
        node = self._data
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = copy.deepcopy(value)

    def reset_to_defaults(self) -> None:
        self._data = copy.deepcopy(DEFAULT_SETTINGS)
