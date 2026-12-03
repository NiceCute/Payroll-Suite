"""Bộ chuẩn hóa xác định (deterministic) cho chuỗi, VNI, Mã NV, Số TK, Mã NH và Số tiền.

Luật R4: ``Số thẻ``, ``Số TK``, ``Mã NH`` luôn là ``str`` (giữ số 0 đầu, bỏ ``.0``; cấm âm/0/khoa học).
Luật R5: Số tiền phải là số nguyên dương trong giới hạn hợp lý kiểm tra bằng ``Decimal`` — KHÔNG tự làm tròn.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

from core.i18n_catalog import tr
from core.vni import is_encoding_ambiguous, is_vni_encoded, smart_to_unicode, vni_to_unicode

__all__ = [
    "AMOUNT_EMPTY",
    "AMOUNT_EXCEL_ERROR",
    "AMOUNT_FRACTIONAL",
    "AMOUNT_NOT_NUMBER",
    "AMOUNT_NOT_POSITIVE",
    "AMOUNT_TOO_LARGE",
    "DEFAULT_MAX_AMOUNT",
    "NormalizationError",
    "clean_text",
    "collapse_whitespace",
    "header_key",
    "is_encoding_ambiguous",
    "is_section_or_total_label",
    "is_vni_encoded",
    "normalize_bank_account",
    "normalize_bank_code_or_account",
    "normalize_employee_id",
    "normalize_nfc",
    "parse_strict_amount",
    "parse_strict_Try_amount",
    "smart_to_unicode",
    "to_unicode_name",
    "unicode_to_ascii_upper",
    "vni_to_unicode",
]

AMOUNT_EMPTY = "AMOUNT_EMPTY"
AMOUNT_NOT_NUMBER = "AMOUNT_NOT_NUMBER"
AMOUNT_EXCEL_ERROR = "AMOUNT_EXCEL_ERROR"
AMOUNT_NOT_POSITIVE = "AMOUNT_NOT_POSITIVE"
AMOUNT_FRACTIONAL = "AMOUNT_FRACTIONAL"
AMOUNT_TOO_LARGE = "AMOUNT_TOO_LARGE"
DEFAULT_MAX_AMOUNT = Decimal("10000000000")  # 10 tỷ VNĐ — cấu hình được theo từng lệnh gọi

_INVISIBLE_CHARS = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))
_DIGITS_DOT_ZERO = re.compile(r"^(\d+)\.0+$")
_SIGNED_ZERO_OR_NEG = re.compile(r"^-\d+(\.\d+)?$|^0+(\.0+)?$")
_EXCEL_SCIENTIFIC = re.compile(r"^[+-]?\d+([.,]\d+)?[eE][+-]\d+$|^[+-]?\d+[.,]\d+[eE]\d+$")
_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?$")
_DIGITS_ONLY = re.compile(r"^\d+$")
_BANK_ACCOUNT_RE = re.compile(r"^\d{6,20}$")
_NON_HEADER_CHARS = re.compile(r"[^A-Z0-9 ]")
_MAX_EXACT_FLOAT_DIGITS = 1e15  # Excel chỉ giữ chính xác 15 chữ số
_SECTION_PREFIXES = ("ATO", "TO ", "TONG", "CONG")


class NormalizationError(ValueError):
    """Giá trị định danh không thể chuẩn hóa an toàn (cần người dùng kiểm tra file gốc)."""


# ----------------------------------------------------------------------------- Chuỗi
def normalize_nfc(text: Any) -> str:
    """Chuẩn hóa Unicode NFC + xóa ký tự vô hình (zero-width, BOM, soft hyphen)."""
    if text is None:
        return ""
    raw = text if isinstance(text, str) else str(text)
    return unicodedata.normalize("NFC", raw).translate(_INVISIBLE_CHARS)


def collapse_whitespace(text: str) -> str:
    """Gộp mọi khoảng trắng (kể cả NBSP, ``\\n``, ``\\t``) thành 1 dấu cách và cắt 2 đầu."""
    return " ".join(text.split())


def clean_text(raw: Any) -> str:
    """NFC + gộp khoảng trắng."""
    return collapse_whitespace(normalize_nfc(raw))


def to_unicode_name(raw: Any, prefer_vni: bool = False) -> str:
    """Họ tên → Unicode NFC có dấu, tự nhận diện VNI-Windows, gọn khoảng trắng."""
    return collapse_whitespace(smart_to_unicode(normalize_nfc(raw), prefer_vni=prefer_vni))


def unicode_to_ascii_upper(text: Any) -> str:
    """Unicode có dấu → IN HOA không dấu, ASCII sạch, khoảng trắng đơn, không dư cuối dòng."""
    collapsed = clean_text(text).replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", collapsed)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    ascii_only = stripped.encode("ascii", "ignore").decode("ascii")
    return collapse_whitespace(ascii_only.upper())


def header_key(raw: Any) -> str:
    """Khóa so khớp tiêu đề: ``"MÃ\\nNHÂN\\nVIÊN"`` → ``"MA NHAN VIEN"`` (bỏ dấu câu)."""
    ascii_upper = unicode_to_ascii_upper(smart_to_unicode(normalize_nfc(raw)))
    return collapse_whitespace(_NON_HEADER_CHARS.sub(" ", ascii_upper))


def is_section_or_total_label(raw: Any) -> bool:
    """Dòng tiêu đề Tổ / Tổng cộng (R1): ``"ATO18: Tổ 1XM"``, ``"Tổng cộng"``, ``"Cộng"``."""
    key = header_key(raw)
    return key == "TO" or key.startswith(_SECTION_PREFIXES)


# ----------------------------------------------------------------------------- Định danh
def _number_to_plain_str(value: bool | int | float | Decimal, field_name: str) -> str:
    if isinstance(value, bool):
        raise NormalizationError(tr("norm.err.bool", field=field_name, value=repr(value)))
    if isinstance(value, int):
        if value <= 0:
            raise NormalizationError(tr("norm.err.non_positive", field=field_name, value=repr(value)))
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise NormalizationError(tr("norm.err.fractional", field=field_name, value=repr(value)))
        if value <= 0:
            raise NormalizationError(tr("norm.err.non_positive", field=field_name, value=repr(value)))
        if abs(value) >= _MAX_EXACT_FLOAT_DIGITS:
            raise NormalizationError(tr("norm.err.precision_lost", field=field_name, value=repr(value)))
        return str(int(value))
    if not value.is_finite() or value != value.to_integral_value():
        raise NormalizationError(tr("norm.err.fractional", field=field_name, value=repr(value)))
    if value <= 0:
        raise NormalizationError(tr("norm.err.non_positive", field=field_name, value=repr(value)))
    return str(int(value))


def _strip_text_identifier(raw: str) -> str:
    text = collapse_whitespace(normalize_nfc(raw))
    if text.startswith("'"):
        text = text[1:].strip()
    if not text:
        return ""
    if _EXCEL_SCIENTIFIC.match(text):
        raise NormalizationError(tr("norm.err.scientific", field="employee_id", value=repr(text)))
    if _SIGNED_ZERO_OR_NEG.match(text):
        raise NormalizationError(tr("norm.err.non_positive", field="employee_id", value=repr(text)))
    match = _DIGITS_DOT_ZERO.match(text)
    return match.group(1) if match else text


def normalize_employee_id(raw: Any) -> str:
    """Chuẩn hóa ``Số thẻ``: ``"09062211"`` giữ nguyên, ``16000001.0 → "16000001"``.

    Mã dạng ngày: chuỗi ``"4/7/2012"`` giữ nguyên; nếu Excel đã đổi thành ô ngày thật thì trả về
    theo quy ước Việt Nam ``ngày/tháng/năm`` không đệm số 0 (ô ngày có giờ khác 0 bị từ chối).
    """
    if raw is None:
        return ""
    if isinstance(raw, datetime):
        if raw.time() != time(0, 0):
            raise NormalizationError(tr("norm.err.datetime", field="employee_id", value=repr(raw)))
        return f"{raw.day}/{raw.month}/{raw.year}"
    if isinstance(raw, date):
        return f"{raw.day}/{raw.month}/{raw.year}"
    if isinstance(raw, (bool, int, float, Decimal)):
        return _number_to_plain_str(raw, "employee_id")
    return _strip_text_identifier(str(raw))


def normalize_bank_code_or_account(raw: Any, *, is_account: bool = False) -> str:
    """Chuẩn hóa ``Số TK`` / ``Mã NH``: luôn ``str`` toàn chữ số dương, giữ số 0 đầu, bỏ ``.0`` và khoảng trắng.

    Khi ``is_account=True`` (hoặc gọi ``normalize_bank_account``), bắt buộc khớp ``^\\d{6,20}$`` (A-23).
    """
    field_name = "bank_account" if is_account else "bank_account/bank_code"
    if raw is None:
        return ""
    if isinstance(raw, (date, datetime)):
        raise NormalizationError(tr("norm.err.datetime", field=field_name, value=repr(raw)))
    if isinstance(raw, (bool, int, float, Decimal)):
        result = _number_to_plain_str(raw, field_name)
    else:
        text = "".join(normalize_nfc(raw).split())
        if text.startswith("'"):
            text = text[1:]
        if not text:
            return ""
        if _EXCEL_SCIENTIFIC.match(text):
            raise NormalizationError(tr("norm.err.scientific", field=field_name, value=repr(text)))
        if _SIGNED_ZERO_OR_NEG.match(text):
            raise NormalizationError(tr("norm.err.non_positive", field=field_name, value=repr(text)))
        match = _DIGITS_DOT_ZERO.match(text)
        result = match.group(1) if match else text
        if not _DIGITS_ONLY.match(result):
            raise NormalizationError(tr("norm.err.invalid_account_format", field=field_name, value=repr(text)))
        if set(result) == {"0"}:
            raise NormalizationError(tr("norm.err.non_positive", field=field_name, value=repr(text)))
    if is_account and not _BANK_ACCOUNT_RE.match(result):
        raise NormalizationError(tr("norm.err.invalid_account_length", value=repr(result)))
    return result


def normalize_bank_account(raw: Any) -> str:
    """Chuẩn hóa nghiêm ngặt Số tài khoản ngân hàng: chỉ nhận chuỗi 6–20 chữ số dương (A-23)."""
    return normalize_bank_code_or_account(raw, is_account=True)


# ----------------------------------------------------------------------------- Số tiền
def parse_strict_amount(raw: Any, *, max_amount: Decimal | None = DEFAULT_MAX_AMOUNT) -> tuple[Decimal | None, str | None]:
    """Kiểm tra số tiền theo R5. Trả ``(Decimal_nguyên_dương, None)`` hoặc ``(None, mã_lỗi)``.

    Mã lỗi: ``AMOUNT_EMPTY``, ``AMOUNT_NOT_NUMBER``, ``AMOUNT_EXCEL_ERROR``,
    ``AMOUNT_NOT_POSITIVE``, ``AMOUNT_FRACTIONAL``, ``AMOUNT_TOO_LARGE``. Không bao giờ làm tròn.
    """
    if raw is None:
        return None, AMOUNT_EMPTY
    if isinstance(raw, bool):
        return None, AMOUNT_NOT_NUMBER
    if isinstance(raw, int):
        value = Decimal(raw)
    elif isinstance(raw, float):
        if not math.isfinite(raw):
            return None, AMOUNT_NOT_NUMBER
        try:
            value = Decimal(repr(raw))
        except InvalidOperation:
            return None, AMOUNT_NOT_NUMBER
    elif isinstance(raw, Decimal):
        if not raw.is_finite():
            return None, AMOUNT_NOT_NUMBER
        value = raw
    elif isinstance(raw, str):
        text = clean_text(raw)
        if not text:
            return None, AMOUNT_EMPTY
        if text.startswith("#"):
            return None, AMOUNT_EXCEL_ERROR
        if not _PLAIN_NUMBER.match(text):
            return None, AMOUNT_NOT_NUMBER
        try:
            value = Decimal(text)
        except InvalidOperation:
            return None, AMOUNT_NOT_NUMBER
    else:
        return None, AMOUNT_NOT_NUMBER
    if value <= 0:
        return None, AMOUNT_NOT_POSITIVE
    if max_amount is not None and value > max_amount:
        return None, AMOUNT_TOO_LARGE
    try:
        if value != value.to_integral_value():
            return None, AMOUNT_FRACTIONAL
        return value.quantize(Decimal(1)), None
    except InvalidOperation:
        return None, AMOUNT_NOT_NUMBER


#: Tên theo đúng chữ ký trong ``docs/PLAN.md`` Mục 2.2 (giữ tương thích hợp đồng).
parse_strict_Try_amount = parse_strict_amount
