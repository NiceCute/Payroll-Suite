"""Định dạng số hiển thị trên giao diện + tùy chọn bảng (Python thuần, không phụ thuộc Qt).

Chỉ phục vụ HIỂN THỊ: không làm tròn, không đổi dữ liệu gốc. Số tiền ``Decimal`` giữ nguyên chữ số lẻ.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

ZERO_DASH = "-"
DENSITY_COMPACT = "compact"
DENSITY_COMFORTABLE = "comfortable"


@dataclass(frozen=True)
class NumberStyle:
    """Kiểu hiển thị số: dấu phân cách hàng nghìn ``.`` (VN) hoặc ``,`` (quốc tế)."""

    thousand_separator: str = "."
    zero_as_dash: bool = True
    negative_parentheses: bool = True

    @property
    def decimal_separator(self) -> str:
        return "," if self.thousand_separator == "." else "."


@dataclass(frozen=True)
class TablePreferences:
    """Tùy chọn hiển thị chung cho mọi ``AccountingTable`` (lấy từ Toolbar → Cài đặt)."""

    number_style: NumberStyle = field(default_factory=NumberStyle)
    zebra: bool = True
    density: str = DENSITY_COMPACT
    freeze_columns: bool = True
    vni_preview: bool = True


def to_decimal(value: Any) -> Decimal | None:
    """Giá trị số → ``Decimal``; chuỗi/None/bool → ``None`` (chuỗi luôn hiển thị nguyên văn)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        try:
            dec = Decimal(repr(value))
        except InvalidOperation:
            return None
        return dec if dec.is_finite() else None
    return None


def format_number(value: Any, style: NumberStyle, decimals: int | None = None) -> str:
    """``1234567`` → ``1.234.567`` (hoặc ``1,234,567``); ``0`` → ``-`` nếu bật kiểu sổ kế toán."""
    dec = to_decimal(value)
    if dec is None:
        return "" if value is None else str(value)
    if dec == 0:
        return ZERO_DASH if style.zero_as_dash else "0"
    if decimals is None:
        exponent = dec.normalize().as_tuple().exponent
        decimals = max(0, -exponent) if isinstance(exponent, int) else 0
    body = f"{abs(dec):,.{decimals}f}"
    int_part, _, frac_part = body.partition(".")
    text = int_part.replace(",", style.thousand_separator)
    if frac_part:
        text = f"{text}{style.decimal_separator}{frac_part}"
    if dec < 0:
        return f"({text})" if style.negative_parentheses else f"-{text}"
    return text


def preferences_from_settings(get: Callable[[str, Any], Any]) -> TablePreferences:
    """Đọc ``TablePreferences`` từ ``SettingsStore.get`` (giá trị lạ → mặc định an toàn)."""
    separator = get("accounting.thousand_separator", ".")
    if separator not in (".", ","):
        separator = "."
    style = NumberStyle(
        thousand_separator=separator,
        zero_as_dash=get("accounting.zero_display", "dash") != "zero",
        negative_parentheses=get("accounting.negative_style", "parentheses") == "parentheses",
    )
    density = get("ui.row_density", DENSITY_COMPACT)
    return TablePreferences(
        number_style=style,
        zebra=bool(get("ui.zebra_rows", True)),
        density=density if density in (DENSITY_COMPACT, DENSITY_COMFORTABLE) else DENSITY_COMPACT,
        freeze_columns=bool(get("accounting.freeze_columns", True)),
        vni_preview=bool(get("accounting.vni_preview", True)),
    )
