"""Quản lý lưu trữ & CRUD cấu hình ngày lễ Việt Nam người dùng chỉnh sửa (``data/vn_holidays_user.json``).

- Lần đầu chưa có file người dùng → tự khởi tạo nguyên tử từ ``templates/vn_holidays.json`` (``BUNDLE_ROOT``).
- Luôn ưu tiên đọc ``data/vn_holidays_user.json`` khi không chỉ định đường dẫn khác.
- File JSON bị hỏng / sai kiểu dữ liệu → ném ``CalendarConfigError`` rõ ràng (A-19).
- Chặn trùng ngày giữa ``lunar`` và ``extra`` trong cùng một năm.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from core.i18n_catalog import tr
from core.logger import get_logger
from core.paths import DATA_DIR, DEFAULT_HOLIDAYS_PATH
from core.timesheet.vn_calendar_validation import (
    CalendarConfigError,
    parse_iso_strict,
    validate_holiday_structure,
)

_log = get_logger(__name__)

USER_HOLIDAYS_PATH: Path = DATA_DIR / "vn_holidays_user.json"

KIND_FIXED_SOLAR = "fixed_solar"
KIND_LUNAR = "lunar"
KIND_EXTRA = "extra"
KIND_WORKDAY_OVERRIDE = "workday_override"
VALID_KINDS: tuple[str, ...] = (KIND_FIXED_SOLAR, KIND_LUNAR, KIND_EXTRA, KIND_WORKDAY_OVERRIDE)


@dataclass(frozen=True, slots=True)
class HolidayEntry:
    entry_id: str
    kind: str  # fixed_solar | lunar | extra | workday_override
    name: str
    month: int
    day: int
    year: int | None = None
    enabled: bool = True

    @property
    def is_recurring(self) -> bool:
        return self.kind == KIND_FIXED_SOLAR

    @property
    def date_display(self) -> str:
        if self.is_recurring or self.year is None:
            return f"{self.day:02d}/{self.month:02d}"
        return f"{self.day:02d}/{self.month:02d}/{self.year:04d}"

    @property
    def sort_key(self) -> tuple[int, int, int, int]:
        order = {KIND_FIXED_SOLAR: 0, KIND_LUNAR: 1, KIND_EXTRA: 2, KIND_WORKDAY_OVERRIDE: 3}.get(self.kind, 9)
        return (0 if self.year is None else self.year, self.month, self.day, order)


@dataclass(frozen=True, slots=True)
class HolidayConfigSnapshot:
    path: Path
    compensate_rest_day_holidays: bool
    entries: tuple[HolidayEntry, ...]
    available_years: tuple[int, ...]


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".vn_holidays_", suffix=".json", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _validate_structure(config: Any, source: Path) -> dict[str, Any]:
    return validate_holiday_structure(config, source)


def _read_json_strict(source: Path) -> dict[str, Any]:
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CalendarConfigError(tr("calendar.err.read_failed", source=source.name, detail=exc)) from exc
    return _validate_structure(raw, source)


def ensure_user_holidays_file(target_path: Path | None = None,
                              template_path: Path | None = None) -> Path:
    """Tạo ``data/vn_holidays_user.json`` từ file mẫu ở lần đầu sử dụng (không ghi đè file đã có)."""
    target = Path(target_path) if target_path is not None else USER_HOLIDAYS_PATH
    tpl = Path(template_path) if template_path is not None else DEFAULT_HOLIDAYS_PATH
    if not target.exists():
        template_cfg = _read_json_strict(tpl)
        _atomic_write_json(target, template_cfg)
        _log.info("Khởi tạo lịch ngày lễ người dùng tại %s từ mẫu %s", target, tpl.name)
    return target


def load_raw_holiday_config(path: Path | None = None) -> tuple[Path, dict[str, Any]]:
    """Đọc file cấu hình; ``path=None`` ưu tiên ``data/vn_holidays_user.json`` (tự khởi tạo nếu chưa có)."""
    source = Path(path) if path is not None else ensure_user_holidays_file()
    return source, _read_json_strict(source)


def save_raw_holiday_config(config: dict[str, Any], path: Path | None = None) -> Path:
    target = Path(path) if path is not None else USER_HOLIDAYS_PATH
    _validate_structure(config, target)
    _atomic_write_json(target, config)
    return target


def _make_entry_id(kind: str, month: int, day: int, year: int | None) -> str:
    if kind == KIND_FIXED_SOLAR:
        return f"fixed:{month:02d}-{day:02d}"
    return f"{kind}:{year:04d}-{month:02d}-{day:02d}"


def _extract_entries(config: dict[str, Any]) -> tuple[list[HolidayEntry], list[int]]:
    entries: list[HolidayEntry] = []
    for item in config.get("fixed_solar", []):
        month, day = int(item["month"]), int(item["day"])
        entries.append(HolidayEntry(
            _make_entry_id(KIND_FIXED_SOLAR, month, day, None), KIND_FIXED_SOLAR,
            str(item.get("name", "")).strip(), month, day, None, bool(item.get("enabled", True)),
        ))
    years_found: list[int] = []
    for y_key, y_cfg in config.get("years", {}).items():
        year = int(y_key)
        years_found.append(year)
        for json_key, kind in (("lunar", KIND_LUNAR), ("extra", KIND_EXTRA),
                               ("workday_overrides", KIND_WORKDAY_OVERRIDE)):
            for item in y_cfg.get(json_key, []):
                raw_date = item.get("date") if isinstance(item, dict) else item
                parsed = parse_iso_strict(raw_date, f"years.{year}.{json_key}")
                name = str(item.get("name", "")).strip() if isinstance(item, dict) else ""
                enabled = bool(item.get("enabled", True)) if isinstance(item, dict) else True
                entries.append(HolidayEntry(
                    _make_entry_id(kind, parsed.month, parsed.day, year), kind, name,
                    parsed.month, parsed.day, year, enabled,
                ))
    entries.sort(key=lambda e: e.sort_key)
    return entries, sorted(set(years_found))


def list_entries(path: Path | None = None, year: int | None = None) -> HolidayConfigSnapshot:
    source, config = load_raw_holiday_config(path)
    entries, years = _extract_entries(config)
    if year is not None:
        entries = [e for e in entries if e.is_recurring or e.year == year]
    return HolidayConfigSnapshot(source, bool(config.get("compensate_rest_day_holidays", True)),
                                 tuple(entries), tuple(years))


def _validate_entry(entry: HolidayEntry) -> HolidayEntry:
    if entry.kind not in VALID_KINDS:
        raise CalendarConfigError(tr("calendar.err.invalid_kind", kind=repr(entry.kind)))
    name = entry.name.strip()
    if not name:
        raise CalendarConfigError(tr("calendar.err.empty_name"))
    if entry.kind == KIND_FIXED_SOLAR:
        try:
            date(2025, int(entry.month), int(entry.day))
        except ValueError as exc:
            raise CalendarConfigError(
                tr("calendar.err.invalid_recurring_date", date=f"{entry.day:02d}/{entry.month:02d}"),
            ) from exc
        eid = _make_entry_id(KIND_FIXED_SOLAR, int(entry.month), int(entry.day), None)
        return HolidayEntry(eid, KIND_FIXED_SOLAR, name, int(entry.month), int(entry.day), None, bool(entry.enabled))
    if entry.year is None or not 1900 <= int(entry.year) <= 2100:
        raise CalendarConfigError(tr("calendar.err.invalid_year", year=repr(entry.year)))
    try:
        date(int(entry.year), int(entry.month), int(entry.day))
    except ValueError as exc:
        raise CalendarConfigError(
            tr("calendar.err.invalid_calendar_date", date=f"{entry.day:02d}/{entry.month:02d}/{entry.year}"),
        ) from exc
    eid = _make_entry_id(entry.kind, int(entry.month), int(entry.day), int(entry.year))
    return HolidayEntry(eid, entry.kind, name, int(entry.month), int(entry.day), int(entry.year), bool(entry.enabled))


def _remove_by_id(config: dict[str, Any], entry_id: str) -> bool:
    fixed = config.setdefault("fixed_solar", [])
    for idx, item in enumerate(fixed):
        if _make_entry_id(KIND_FIXED_SOLAR, int(item["month"]), int(item["day"]), None) == entry_id:
            fixed.pop(idx)
            return True
    years = config.setdefault("years", {})
    for y_key, y_cfg in list(years.items()):
        if not isinstance(y_cfg, dict):
            continue
        year = int(y_key)
        for json_key, kind in (("lunar", KIND_LUNAR), ("extra", KIND_EXTRA),
                               ("workday_overrides", KIND_WORKDAY_OVERRIDE)):
            items = y_cfg.get(json_key, [])
            for idx, item in enumerate(items):
                raw_date = item.get("date") if isinstance(item, dict) else item
                parsed = date.fromisoformat(str(raw_date))
                if _make_entry_id(kind, parsed.month, parsed.day, year) == entry_id:
                    items.pop(idx)
                    return True
    return False


def _insert_entry(config: dict[str, Any], entry: HolidayEntry) -> None:
    if entry.kind == KIND_FIXED_SOLAR:
        fixed = config.setdefault("fixed_solar", [])
        if any(int(i["month"]) == entry.month and int(i["day"]) == entry.day for i in fixed):
            raise CalendarConfigError(tr("calendar.err.duplicate_fixed", date=entry.date_display))
        fixed.append({"month": entry.month, "day": entry.day, "name": entry.name, "enabled": entry.enabled})
        fixed.sort(key=lambda i: (int(i["month"]), int(i["day"])))
        return
    assert entry.year is not None
    y_cfg = config.setdefault("years", {}).setdefault(str(entry.year), {"lunar": [], "extra": []})
    json_key = {KIND_LUNAR: "lunar", KIND_EXTRA: "extra", KIND_WORKDAY_OVERRIDE: "workday_overrides"}[entry.kind]
    iso = date(entry.year, entry.month, entry.day).isoformat()
    check_groups = ("lunar", "extra") if entry.kind in (KIND_LUNAR, KIND_EXTRA) else (json_key,)
    for grp in check_groups:
        grp_items = y_cfg.get(grp, [])
        if any((i.get("date") if isinstance(i, dict) else str(i)) == iso for i in grp_items):
            raise CalendarConfigError(tr("calendar.err.duplicate_date", date=entry.date_display))
    items = y_cfg.setdefault(json_key, [])
    items.append({"date": iso, "name": entry.name, "enabled": entry.enabled})
    items.sort(key=lambda i: str(i.get("date") if isinstance(i, dict) else i))


def upsert_entry(entry: HolidayEntry, original_id: str | None = None,
                 path: Path | None = None) -> HolidayConfigSnapshot:
    source, config = load_raw_holiday_config(path)
    clean = _validate_entry(entry)
    if original_id is not None and not _remove_by_id(config, original_id):
        raise CalendarConfigError(tr("calendar.err.entry_not_found", entry_id=original_id))
    _insert_entry(config, clean)
    save_raw_holiday_config(config, source)
    _log.info("Cập nhật lịch ngày lễ (%s): %s - %s", clean.kind, clean.date_display, clean.name)
    return list_entries(source)


def delete_entry(entry_id: str, path: Path | None = None) -> HolidayConfigSnapshot:
    source, config = load_raw_holiday_config(path)
    if not _remove_by_id(config, entry_id):
        raise CalendarConfigError(tr("calendar.err.entry_not_found", entry_id=entry_id))
    save_raw_holiday_config(config, source)
    _log.info("Xóa mục lịch ngày lễ: %s", entry_id)
    return list_entries(source)


def toggle_entry(entry_id: str, enabled: bool, path: Path | None = None) -> HolidayConfigSnapshot:
    source, config = load_raw_holiday_config(path)
    entries, _ = _extract_entries(config)
    target = next((e for e in entries if e.entry_id == entry_id), None)
    if target is None:
        raise CalendarConfigError(tr("calendar.err.entry_not_found", entry_id=entry_id))
    updated = HolidayEntry(target.entry_id, target.kind, target.name, target.month, target.day, target.year, enabled)
    return upsert_entry(updated, original_id=entry_id, path=source)


def set_compensate_rest_day(enabled: bool, path: Path | None = None) -> HolidayConfigSnapshot:
    source, config = load_raw_holiday_config(path)
    config["compensate_rest_day_holidays"] = bool(enabled)
    save_raw_holiday_config(config, source)
    _log.info("Cập nhật nghỉ bù khi lễ trùng Chủ nhật = %s", bool(enabled))
    return list_entries(source)


def restore_defaults(path: Path | None = None,
                     template_path: Path | None = None) -> HolidayConfigSnapshot:
    target = Path(path) if path is not None else USER_HOLIDAYS_PATH
    tpl = Path(template_path) if template_path is not None else DEFAULT_HOLIDAYS_PATH
    template_cfg = _read_json_strict(tpl)
    save_raw_holiday_config(template_cfg, target)
    _log.info("Đã khôi phục lịch ngày lễ mặc định tại %s", target)
    return list_entries(target)
