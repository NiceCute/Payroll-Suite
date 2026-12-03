"""Lịch tháng Việt Nam cho Chấm công ``B_CC+OT`` (không phụ thuộc Excel/GUI).

- Số ngày thực tế của tháng (28/29/30/31), ngày nghỉ hằng tuần (mặc định Chủ nhật — khớp công thức
  mẫu ``=IF(WEEKDAY(E$5)=1,"","X")``), thứ Bảy (nhà máy vẫn làm việc).
- Ngày lễ: ưu tiên đọc ``data/vn_holidays_user.json`` (tự khởi tạo từ ``templates/vn_holidays.json`` lần đầu),
  hỗ trợ lễ lặp hằng năm ``dd/mm``, lễ/nghỉ theo năm ``dd/mm/yyyy``, ngày đi làm bù (override ngày thường),
  bật/tắt từng ngày lễ và bật/tắt nghỉ bù khi lễ trùng Chủ nhật.
- Năm chưa cấu hình Âm lịch → KHÔNG đoán; trả cảnh báo ``YEAR_NOT_CONFIGURED`` để kế toán bổ sung.
"""

from __future__ import annotations

import calendar as _stdcal
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from core.i18n_catalog import tr
from core.timesheet import vn_calendar_store as _store
from core.timesheet.vn_calendar_store import CalendarConfigError, DEFAULT_HOLIDAYS_PATH, USER_HOLIDAYS_PATH
from core.timesheet.vn_calendar_validation import parse_iso_strict, validate_holiday_structure

__all__ = [
    "COMPENSATORY_PREFIX",
    "CalendarConfigError",
    "DEFAULT_HOLIDAYS_PATH",
    "MonthCalendar",
    "USER_HOLIDAYS_PATH",
    "WARN_YEAR_NOT_CONFIGURED",
    "days_in_month",
    "get_month_calendar",
    "is_sunday",
    "load_holiday_config",
    "year_holidays",
    "year_workday_overrides",
]

WARN_YEAR_NOT_CONFIGURED = "YEAR_NOT_CONFIGURED"
COMPENSATORY_PREFIX = "Nghỉ bù: "


@dataclass(frozen=True, slots=True)
class MonthCalendar:
    year: int
    month: int
    days_in_month: int
    rest_days: frozenset[int]  # Ngày nghỉ hằng tuần (Chủ nhật) — đã loại ngày đi làm bù
    saturdays: frozenset[int]
    holidays: dict[int, str] = field(default_factory=dict)  # ngày → tên lễ (gồm nghỉ bù, đã loại ngày làm bù)
    warnings: tuple[str, ...] = ()
    workday_overrides: dict[int, str] = field(default_factory=dict)  # ngày → ghi chú ngày đi làm bù

    @property
    def sundays(self) -> frozenset[int]:
        return frozenset(d for d in range(1, self.days_in_month + 1) if date(self.year, self.month, d).weekday() == 6)

    @property
    def weekend_days(self) -> frozenset[int]:
        return self.saturdays | self.sundays

    def is_rest_day(self, day: int) -> bool:
        return day in self.rest_days

    def is_holiday(self, day: int) -> bool:
        return day in self.holidays

    def is_workday_override(self, day: int) -> bool:
        return day in self.workday_overrides

    def working_days(self) -> list[int]:
        """Ngày làm việc thường: không phải ngày nghỉ hằng tuần, không phải ngày lễ."""
        return [d for d in range(1, self.days_in_month + 1) if d not in self.rest_days and d not in self.holidays]

    def paid_holidays(self) -> list[int]:
        """Ngày lễ rơi vào ngày làm việc (được tính công lễ ``L``)."""
        return sorted(d for d in self.holidays if d not in self.rest_days)

    def overtime_rest_days(self) -> list[int]:
        """Ngày Chủ nhật (trừ làm bù) + ngày lễ — nơi phân bổ giờ ``Ca 4`` (CN)."""
        return sorted(self.rest_days | set(self.holidays))


def days_in_month(year: int, month: int) -> int:
    _validate(year, month)
    return _stdcal.monthrange(year, month)[1]


def is_sunday(value: date) -> bool:
    return value.weekday() == 6


def _validate(year: int, month: int) -> None:
    if not isinstance(year, int) or isinstance(year, bool) or not 1900 <= year <= 2100:
        raise CalendarConfigError(tr("calendar.err.invalid_year", year=repr(year)))
    if not isinstance(month, int) or isinstance(month, bool) or not 1 <= month <= 12:
        raise CalendarConfigError(tr("calendar.err.invalid_month", month=repr(month)))


def load_holiday_config(path: Path | None = None) -> dict[str, Any]:
    """Đọc cấu hình ngày lễ: ưu tiên ``data/vn_holidays_user.json`` khi ``path=None``."""
    _source, config = _store.load_raw_holiday_config(path)
    return config


def _parse_iso(text: Any, where: str) -> date:
    return parse_iso_strict(text, where)


def _is_enabled(item: Any) -> bool:
    return bool(item.get("enabled", True)) if isinstance(item, dict) else True


def year_holidays(year: int, config: dict[str, Any]) -> tuple[dict[date, str], list[str]]:
    """Mọi ngày lễ đang BẬT của năm (chưa tính nghỉ bù) + cảnh báo cấu hình."""
    result: dict[date, str] = {}
    warnings: list[str] = []
    for item in config.get("fixed_solar", []):
        if not _is_enabled(item):
            continue
        try:
            result[date(year, int(item["month"]), int(item["day"]))] = str(item.get("name", ""))
        except (KeyError, ValueError, TypeError) as exc:
            raise CalendarConfigError(tr("calendar.err.invalid_fixed_item", item=repr(item))) from exc
    year_cfg = config.get("years", {}).get(str(year))
    if not year_cfg or (not year_cfg.get("lunar") and not year_cfg.get("extra")):
        warnings.append(WARN_YEAR_NOT_CONFIGURED)
        if not year_cfg:
            return result, warnings
    for group in ("lunar", "extra"):
        for item in year_cfg.get(group, []):
            if not _is_enabled(item):
                continue
            day = _parse_iso(item.get("date") if isinstance(item, dict) else item, f"years.{year}.{group}")
            if day.year != year:
                raise CalendarConfigError(tr("calendar.err.wrong_year", date=day.isoformat(), year=year))
            result.setdefault(day, str(item.get("name", "")) if isinstance(item, dict) else "")
    return result, warnings


def year_workday_overrides(year: int, config: dict[str, Any]) -> dict[date, str]:
    """Các ngày đi làm bù đang BẬT của năm (biến Chủ nhật / ngày lễ thành ngày làm việc bình thường)."""
    year_cfg = config.get("years", {}).get(str(year))
    if not isinstance(year_cfg, dict):
        return {}
    overrides: dict[date, str] = {}
    for item in year_cfg.get("workday_overrides", []):
        if not _is_enabled(item):
            continue
        day = _parse_iso(item.get("date") if isinstance(item, dict) else item, f"years.{year}.workday_overrides")
        if day.year != year:
            raise CalendarConfigError(tr("calendar.err.wrong_year", date=day.isoformat(), year=year))
        overrides[day] = str(item.get("name", "")) if isinstance(item, dict) else ""
    return overrides


def _with_compensation(holidays: dict[date, str], rest_weekdays: set[int],
                       workday_overrides: set[date]) -> dict[date, str]:
    """Ngày lễ trùng ngày nghỉ hằng tuần → nghỉ bù ngày làm việc kế tiếp chưa phải ngày lễ."""
    result = dict(holidays)
    for day in sorted(holidays):
        if day.weekday() not in rest_weekdays or day in workday_overrides:
            continue
        candidate = day + timedelta(days=1)
        while (candidate.weekday() in rest_weekdays and candidate not in workday_overrides) or candidate in result:
            candidate += timedelta(days=1)
        result[candidate] = COMPENSATORY_PREFIX + holidays[day]
    return result


def get_month_calendar(year: int, month: int, holidays_path: Path | None = None,
                       config: dict[str, Any] | None = None) -> MonthCalendar:
    """Lịch đầy đủ của tháng ``month/year`` (tính cả năm trước để bắt nghỉ bù vắt tháng)."""
    _validate(year, month)
    cfg = validate_holiday_structure(config, Path("config")) if config is not None else load_holiday_config(holidays_path)
    rest_weekdays = {int(x) for x in cfg.get("weekly_rest_weekdays", [6])}
    if not rest_weekdays <= set(range(7)):
        raise CalendarConfigError(tr("calendar.err.invalid_rest_weekdays", value=repr(sorted(rest_weekdays))))
    all_days: dict[date, str] = {}
    all_overrides: dict[date, str] = {}
    warnings: list[str] = []
    for y in (year - 1, year):
        days, warns = year_holidays(y, cfg)
        all_days.update(days)
        all_overrides.update(year_workday_overrides(y, cfg))
        if y == year:
            warnings.extend(warns)
    override_dates = set(all_overrides)
    for d in override_dates:
        all_days.pop(d, None)
    if cfg.get("compensate_rest_day_holidays", True):
        all_days = _with_compensation(all_days, rest_weekdays, override_dates)
    for d in override_dates:
        all_days.pop(d, None)
    n_days = _stdcal.monthrange(year, month)[1]
    month_overrides = {d.day: name for d, name in sorted(all_overrides.items()) if d.year == year and d.month == month}
    rest = frozenset(
        d for d in range(1, n_days + 1)
        if date(year, month, d).weekday() in rest_weekdays and d not in month_overrides
    )
    saturdays = frozenset(d for d in range(1, n_days + 1) if date(year, month, d).weekday() == 5)
    holidays = {d.day: name for d, name in sorted(all_days.items()) if d.year == year and d.month == month}
    return MonthCalendar(year, month, n_days, rest, saturdays, holidays, tuple(warnings), month_overrides)
