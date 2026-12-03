"""Thuật toán phân bổ thuần (không Excel): điền công Ca 1 và rải giờ tăng ca Ca 2..Ca 4.

Mọi phép tính dùng ``Decimal`` để tổng ngày công & giờ tăng ca khớp TUYỆT ĐỐI với mục tiêu
(giữ nguyên phần lẻ ngày công, KHÔNG làm tròn lên/xuống, không sai số dấu phẩy động).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal

HALF = Decimal("0.5")
_QUANTA = (Decimal("0.5"), Decimal("0.1"), Decimal("0.01"), Decimal("0.001"))


@dataclass(slots=True)
class AttendanceResult:
    marks: dict[int, str | Decimal] = field(default_factory=dict)  # ngày → "X" / "N" / Decimal (0 < v < 1)
    target: Decimal = Decimal(0)
    placed: Decimal = Decimal(0)

    @property
    def shortfall(self) -> Decimal:
        return self.target - self.placed


def _place_fraction(marks: dict[int, str | Decimal], frac: Decimal, workdays: list[int],
                    holidays: list[int], ak_last_day: int | None) -> bool:
    """Đặt phần lẻ ``0 < frac < 1`` (``frac != 0.5``) vào 1 ô có ngày ``<= ak_last_day`` để ``AK = SUM(...)`` cộng đủ."""
    free_work = [d for d in workdays if d not in marks]
    free_hol = [d for d in holidays if d not in marks]
    for pool in (free_work, free_hol):
        eligible = [d for d in pool if ak_last_day is None or d <= ak_last_day]
        if eligible:
            marks[eligible[0]] = frac
            return True
    if ak_last_day is None:
        return False
    # Chống bẫy SHORT_SUM_FORMULA (vd AK291 kéo thiếu ngày 31): đổi 1 ô "X" sang ngày trống > ak_last_day.
    spare_after = [d for d in free_work + free_hol if d > ak_last_day]
    if not spare_after:
        return False
    swap_candidates = [d for d in reversed(workdays) if d <= ak_last_day and marks.get(d) == "X"]
    if not swap_candidates:
        swap_candidates = [d for d in reversed(holidays) if d <= ak_last_day and marks.get(d) == "X"]
    if not swap_candidates:
        return False
    marks[spare_after[0]] = "X"
    marks[swap_candidates[0]] = frac
    return True


def fill_attendance(target: Decimal, workdays: list[int], paid_holidays: list[int],
                    holiday_mark: str = "X", ak_last_day: int | None = None) -> AttendanceResult:
    """Điền Ca 1 giữ nguyên phần lẻ bằng ``Decimal`` (KHÔNG làm tròn lên/xuống, xuất chuẩn ký hiệu file gốc).

    - Phần nguyên ``whole``: điền ``"X"`` phủ hết ``paid_holidays`` trước rồi tới ``workdays`` theo thứ tự ngày.
    - Phần lẻ ``frac == 0.5``: điền ``"N"`` vào 1 ngày làm việc còn trống (hoặc ngày lễ còn trống nếu hết ngày thường).
    - Phần lẻ ``0 < frac < 1`` khác ``0.5``: điền thẳng ``Decimal`` chính xác vào 1 ngày còn trống ``<= ak_last_day``
      (nếu mọi ngày ``<= ak_last_day`` đã lấp ``"X"`` mà còn ngày trống ``> ak_last_day``, tự chuyển 1 ô ``"X"`` sang
      ngày đó để nhường chỗ cho ``frac``, bảo đảm ``AK = SUM(...)`` cộng đủ và ``AO == 0``).
    """
    clean_target = max(Decimal(target), Decimal(0))
    result = AttendanceResult(target=clean_target)
    if clean_target <= 0:
        return result

    holidays_sorted = sorted(dict.fromkeys(paid_holidays))
    holiday_set = set(holidays_sorted)
    workdays_sorted = sorted(d for d in dict.fromkeys(workdays) if d not in holiday_set)

    whole = int(clean_target)
    frac = clean_target - Decimal(whole)

    remaining_whole = whole
    for day in holidays_sorted:
        if remaining_whole <= 0:
            break
        result.marks[day] = holiday_mark
        remaining_whole -= 1
    for day in workdays_sorted:
        if remaining_whole <= 0:
            break
        result.marks[day] = "X"
        remaining_whole -= 1

    if remaining_whole == 0 and frac > 0:
        if frac == HALF:
            spare = [d for d in workdays_sorted if d not in result.marks] + [
                d for d in holidays_sorted if d not in result.marks
            ]
            if spare:
                result.marks[spare[0]] = "N"
        else:
            _place_fraction(result.marks, frac.normalize(), workdays_sorted, holidays_sorted, ak_last_day)

    placed = Decimal(0)
    for mark in result.marks.values():
        if mark in ("X", "L"):
            placed += 1
        elif mark == "N":
            placed += HALF
        elif isinstance(mark, Decimal):
            placed += mark
    result.placed = placed
    return result


def quantum_for(value: Decimal) -> Decimal:
    """Bước giờ nhỏ nhất biểu diễn đúng ``value`` (ưu tiên 0.5 → 0.1 → 0.01 → 0.001)."""
    value = Decimal(value)
    for quantum in _QUANTA:
        if value % quantum == 0:
            return quantum
    return Decimal(1).scaleb(value.normalize().as_tuple().exponent)  # type: ignore[arg-type]


def evenly_spaced(days: list[int], count: int) -> list[int]:
    """Chọn ``count`` ngày dàn đều trên danh sách ``days`` (đã sắp xếp)."""
    ordered = sorted(days)
    n = len(ordered)
    if count >= n:
        return ordered
    return [ordered[math.floor((j + 0.5) * n / count)] for j in range(count)]


def spread_hours(total: Decimal, days: list[int], daily_cap: Decimal,
                 chunk: Decimal = Decimal(1)) -> tuple[dict[int, Decimal], Decimal]:
    """Rải ``total`` giờ đều trên ``days``, mỗi ngày ≤ ``daily_cap``. Trả ``(ngày → giờ, giờ không xếp được)``.

    Số ngày dùng ≈ ``total / chunk`` (mặc định 1h/ngày) để mỗi ô là số giờ dễ đọc, dàn đều cả tháng.
    """
    total = Decimal(total)
    if total <= 0 or not days:
        return {}, max(total, Decimal(0))
    quantum = min(quantum_for(total), quantum_for(Decimal(daily_cap)))
    units_total = int(total / quantum)
    cap_units = int(Decimal(daily_cap) / quantum)
    placed_units = min(units_total, cap_units * len(days))
    if placed_units <= 0:
        return {}, total
    wanted = max(1, math.ceil(Decimal(placed_units) * quantum / Decimal(chunk)))
    count = min(len(days), max(wanted, math.ceil(placed_units / cap_units)))
    count = min(count, placed_units)
    base, extra = divmod(placed_units, count)
    selected = evenly_spaced(days, count)
    extra_days = set(evenly_spaced(selected, extra)) if extra else set()
    hours = {day: (base + (1 if day in extra_days else 0)) * quantum for day in selected}
    hours = {day: value for day, value in hours.items() if value > 0}
    return hours, total - placed_units * quantum
