"""Quy tắc trường dữ liệu ngân hàng theo sheet "Hướng dẫn nhập liệu" (ACB & Thông thường).

- Số tiền: số nguyên > 0, không thập phân.
- Tên NV / Nội dung / Tiêu đề: không dấu tiếng Việt (chỉ ASCII), không dư khoảng trắng cuối dòng.
- Nội dung giao dịch: tối đa 174 ký tự, không chứa ``#``.
- File Thông thường: bắt buộc Mã ngân hàng (chuỗi số).
Mã vi phạm là hằng chuỗi (khóa i18n ``bank_rule.<MÃ>``) — tầng GUI hiển thị thông điệp song ngữ.
"""

from __future__ import annotations

import unicodedata
from decimal import Decimal
from typing import Any

from core.i18n_catalog import tr
from core.models import BankType, DisbursementMode
from core.normalize import collapse_whitespace, normalize_nfc

MAX_DESCRIPTION_LENGTH = 174
RULE_EMPTY = "EMPTY"
RULE_NOT_ASCII = "NOT_ASCII"  # Còn dấu tiếng Việt / ký tự ngoài ASCII
RULE_TRAILING_SPACE = "TRAILING_SPACE"
RULE_LEADING_SPACE = "LEADING_SPACE"
RULE_DOUBLE_SPACE = "DOUBLE_SPACE"
RULE_HAS_HASH = "HAS_HASH"
RULE_TOO_LONG = "TOO_LONG"
RULE_CONTROL_CHAR = "CONTROL_CHAR"
RULE_AMOUNT_NOT_POSITIVE_INTEGER = "AMOUNT_NOT_POSITIVE_INTEGER"
RULE_BANK_CODE_MISSING = "BANK_CODE_MISSING"
RULE_BANK_CODE_INVALID = "BANK_CODE_INVALID"
RULE_ACCOUNT_INVALID = "ACCOUNT_INVALID"


class BankRuleError(ValueError):
    """Giá trị cấu hình (Tiêu đề A1 / Nội dung giao dịch) vi phạm quy tắc ngân hàng."""

    def __init__(self, field_name: str, violations: list[str]) -> None:
        super().__init__(tr("bank_rule.err.violation", field=field_name, violations=", ".join(violations)))
        self.field_name = field_name
        self.violations = violations


def validate_text_field(text: Any, max_length: int | None = None, allow_hash: bool = True,
                        required: bool = True) -> list[str]:
    """Kiểm tra 1 chuỗi tải lên ngân hàng; trả danh sách mã vi phạm (rỗng = hợp lệ)."""
    value = "" if text is None else normalize_nfc(text)
    if not value.strip():
        return [RULE_EMPTY] if required else []
    violations: list[str] = []
    if any(ord(ch) > 127 for ch in value):
        violations.append(RULE_NOT_ASCII)
    if any(ord(ch) < 32 for ch in value):
        violations.append(RULE_CONTROL_CHAR)
    if value != value.rstrip():
        violations.append(RULE_TRAILING_SPACE)
    if value != value.lstrip():
        violations.append(RULE_LEADING_SPACE)
    if "  " in value.strip():
        violations.append(RULE_DOUBLE_SPACE)
    if not allow_hash and "#" in value:
        violations.append(RULE_HAS_HASH)
    if max_length is not None and len(value) > max_length:
        violations.append(RULE_TOO_LONG)
    return violations


def validate_beneficiary_name(name: Any) -> list[str]:
    return validate_text_field(name)


def validate_description(text: Any) -> list[str]:
    return validate_text_field(text, MAX_DESCRIPTION_LENGTH, allow_hash=False)


def validate_title(text: Any) -> list[str]:
    """Tiêu đề A1: "Nhập nội dung giao dịch tổng và bỏ dấu" — cùng bộ quy tắc với Nội dung giao dịch."""
    return validate_text_field(text, MAX_DESCRIPTION_LENGTH, allow_hash=False)


def validate_amount(amount: Any) -> list[str]:
    if isinstance(amount, bool) or not isinstance(amount, (int, Decimal)):
        return [RULE_AMOUNT_NOT_POSITIVE_INTEGER]
    value = Decimal(amount)
    if not value.is_finite() or value <= 0 or value != value.to_integral_value():
        return [RULE_AMOUNT_NOT_POSITIVE_INTEGER]
    return []


def validate_bank_upload_fields(name: str, amount: Decimal, description: str, bank_code: str,
                                bank_type: BankType, bank_account: str | None = None) -> list[str]:
    """Kiểm tra trọn bộ 1 dòng tải lên (chữ ký theo ``docs/PLAN.md`` Mục 2.2). Mã có tiền tố trường."""
    violations = [f"name:{code}" for code in validate_beneficiary_name(name)]
    violations += [f"amount:{code}" for code in validate_amount(amount)]
    violations += [f"description:{code}" for code in validate_description(description)]
    if bank_type is BankType.THONG_THUONG:
        if not bank_code:
            violations.append(f"bank_code:{RULE_BANK_CODE_MISSING}")
        elif not bank_code.isdigit():
            violations.append(f"bank_code:{RULE_BANK_CODE_INVALID}")
    if bank_account is not None and not (bank_account.isdigit() and len(bank_account) >= 4):
        violations.append(f"bank_account:{RULE_ACCOUNT_INVALID}")
    return violations


def to_bank_ascii(text: Any, upper: bool = True) -> str:
    """Gợi ý chuỗi hợp lệ: bỏ dấu TV, bỏ ``#``, gộp khoảng trắng, cắt 2 đầu (KHÔNG tự cắt độ dài)."""
    cleaned = normalize_nfc(text).replace("#", " ").replace("đ", "d").replace("Đ", "D")
    stripped = "".join(ch for ch in unicodedata.normalize("NFD", cleaned) if not unicodedata.combining(ch))
    ascii_only = collapse_whitespace(stripped.encode("ascii", "ignore").decode("ascii"))
    return ascii_only.upper() if upper else ascii_only


def suggest_sync_texts(mode: DisbursementMode, month: int, year: int) -> tuple[str, str]:
    """Gợi ý (Tiêu đề A1, Nội dung giao dịch) cho ô nhập trên Tab 1 — người dùng tự bật/sửa."""
    if mode is DisbursementMode.SALARY_ADVANCE:
        return (f"CHI HO TAM UNG LUONG THANG {month} NAM {year}", f"TAM UNG LUONG THANG {month:02d}/{year}")
    return (f"CHI HO LUONG THANG {month} NAM {year}", f"CHI LUONG THANG {month:02d}/{year}")


def check_sync_texts(update_title: bool, title: str, update_description: bool, description: str) -> None:
    """Chặn ngay khi người dùng BẬT cập nhật đồng bộ mà nội dung vi phạm quy tắc ngân hàng."""
    if update_title and (violations := validate_title(title)):
        raise BankRuleError("title", violations)
    if update_description and (violations := validate_description(description)):
        raise BankRuleError("description", violations)
