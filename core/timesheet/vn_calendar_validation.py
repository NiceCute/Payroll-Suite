"""Kiểm tra sâu cấu trúc JSON lịch ngày lễ Việt Nam (A-19) — chuyển mọi lỗi kiểu sang ``CalendarConfigError``."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from core.i18n_catalog import tr


class CalendarConfigError(ValueError):
    """File cấu hình ngày lễ sai định dạng hoặc tham số ngày/tháng/năm không hợp lệ."""


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_iso_strict(raw: Any, where: str) -> date:
    if not isinstance(raw, str) or not raw.strip():
        raise CalendarConfigError(tr("calendar.err.invalid_date", value=repr(raw), where=where))
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise CalendarConfigError(tr("calendar.err.invalid_date", value=raw, where=where)) from exc


def _validate_fixed_solar(items: Any, source: Path) -> None:
    if not isinstance(items, list):
        raise CalendarConfigError(tr("calendar.err.invalid_field", field="fixed_solar", source=source.name))
    seen: set[tuple[int, int]] = set()
    for item in items:
        if not isinstance(item, dict):
            raise CalendarConfigError(tr("calendar.err.invalid_fixed_item", item=repr(item)))
        m_raw, d_raw = item.get("month"), item.get("day")
        if not (_is_strict_int(m_raw) and _is_strict_int(d_raw)):
            raise CalendarConfigError(tr("calendar.err.invalid_fixed_item", item=repr(item)))
        try:
            date(2025, m_raw, d_raw)
        except ValueError as exc:
            raise CalendarConfigError(tr("calendar.err.invalid_fixed_item", item=repr(item))) from exc
        if "name" in item and not isinstance(item["name"], str):
            raise CalendarConfigError(tr("calendar.err.invalid_fixed_item", item=repr(item)))
        if "enabled" in item and not isinstance(item["enabled"], bool):
            raise CalendarConfigError(tr("calendar.err.invalid_fixed_item", item=repr(item)))
        key = (m_raw, d_raw)
        if key in seen:
            raise CalendarConfigError(tr("calendar.err.duplicate_fixed", date=f"{d_raw:02d}/{m_raw:02d}"))
        seen.add(key)


def _validate_year_group(year: int, group: str, items: Any, source: Path) -> list[date]:
    if not isinstance(items, list):
        raise CalendarConfigError(
            tr("calendar.err.invalid_field", field=f"years.{year}.{group}", source=source.name),
        )
    dates: list[date] = []
    for item in items:
        if isinstance(item, dict):
            raw_date = item.get("date")
            if "name" in item and not isinstance(item["name"], str):
                raise CalendarConfigError(tr("calendar.err.invalid_date", value=repr(item), where=f"years.{year}.{group}"))
            if "enabled" in item and not isinstance(item["enabled"], bool):
                raise CalendarConfigError(tr("calendar.err.invalid_date", value=repr(item), where=f"years.{year}.{group}"))
        elif isinstance(item, str):
            raw_date = item
        else:
            raise CalendarConfigError(tr("calendar.err.invalid_date", value=repr(item), where=f"years.{year}.{group}"))
        parsed = parse_iso_strict(raw_date, f"years.{year}.{group}")
        if parsed.year != year:
            raise CalendarConfigError(tr("calendar.err.wrong_year", date=parsed.isoformat(), year=year))
        dates.append(parsed)
    return dates


def validate_holiday_structure(config: Any, source: Path) -> dict[str, Any]:
    """Kiểm tra sâu toàn bộ kiểu dữ liệu JSON & chặn trùng ngày giữa ``lunar`` và ``extra``."""
    if not isinstance(config, dict):
        raise CalendarConfigError(tr("calendar.err.root_not_object", source=source.name))
    if "weekly_rest_weekdays" in config:
        rest = config["weekly_rest_weekdays"]
        if not isinstance(rest, list) or any(not _is_strict_int(x) or not 0 <= x <= 6 for x in rest):
            raise CalendarConfigError(tr("calendar.err.invalid_rest_weekdays", value=repr(rest)))
    if "compensate_rest_day_holidays" in config and not isinstance(config["compensate_rest_day_holidays"], bool):
        raise CalendarConfigError(
            tr("calendar.err.invalid_field", field="compensate_rest_day_holidays", source=source.name),
        )
    if "fixed_solar" in config:
        _validate_fixed_solar(config["fixed_solar"], source)
    if "years" in config:
        years = config["years"]
        if not isinstance(years, dict):
            raise CalendarConfigError(tr("calendar.err.invalid_field", field="years", source=source.name))
        for y_key, y_cfg in years.items():
            try:
                year = int(y_key)
                if not 1900 <= year <= 2100:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise CalendarConfigError(tr("calendar.err.invalid_year", year=repr(y_key))) from exc
            if not isinstance(y_cfg, dict):
                raise CalendarConfigError(tr("calendar.err.invalid_field", field=f"years.{year}", source=source.name))
            holiday_dates: set[date] = set()
            for group in ("lunar", "extra"):
                if group not in y_cfg:
                    continue
                for parsed in _validate_year_group(year, group, y_cfg[group], source):
                    if parsed in holiday_dates:
                        raise CalendarConfigError(tr("calendar.err.duplicate_date", date=parsed.strftime("%d/%m/%Y")))
                    holiday_dates.add(parsed)
            if "workday_overrides" in y_cfg:
                seen_ov: set[date] = set()
                for parsed in _validate_year_group(year, "workday_overrides", y_cfg["workday_overrides"], source):
                    if parsed in seen_ov:
                        raise CalendarConfigError(tr("calendar.err.duplicate_date", date=parsed.strftime("%d/%m/%Y")))
                    seen_ov.add(parsed)
    return config
