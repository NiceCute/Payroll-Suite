"""Từ điển đồng nghĩa tiêu đề cột + dò dòng tiêu đề (dùng chung cho nạp Master & nhận diện bố cục M3).

Mọi tiêu đề được so khớp qua ``header_key`` (IN HOA không dấu, bỏ dấu câu, gộp ``\\n``).
Mức tin cậy: khớp nguyên văn = 1.0, khớp chứa cụm từ = 0.9, khớp gần đúng (fuzzy) = tỷ_lệ × 0.9.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from core.models import SheetGrid
from core.normalize import header_key

ACCOUNT_HEADERS = (
    "SO TAI KHOAN", "SO TK", "STK", "TAI KHOAN",
    "SO TAI KHOAN NGAN HANG", "SO TK NGAN HANG", "STK NGAN HANG", "TAI KHOAN NGAN HANG",
    "TAI KHOAN NHAN TIEN", "SO TAI KHOAN NHAN TIEN",
    "SO TAI KHOAN THU HUONG", "TAI KHOAN THU HUONG",
)
EMPLOYEE_ID_HEADERS = ("SO THE", "SOTHE", "MA NV", "MANV", "MA NHAN VIEN", "MSNV", "MA SO NV", "MA SO NHAN VIEN")
PERSON_NAME_HEADERS = ("HO VA TEN", "HO TEN", "TEN NHAN VIEN", "HO VA TEN NHAN VIEN", "TEN NV")
BANK_CODE_HEADERS = ("MA NH", "MA NGAN HANG")
TRANSFER_NAME_TOKENS = ("TEN CHUYEN KHOAN", "KHONG DAU")
AMOUNT_HEADERS = (
    "SO TIEN", "THUC LANH", "THUC NHAN", "CON LANH", "SO TIEN TAM UNG", "TIEN TAM UNG",
    "SO TIEN CHUYEN KHOAN", "TIEN CHUYEN KHOAN", "TONG TIEN CHUYEN KHOAN",
)
DESCRIPTION_HEADERS = ("NOI DUNG GIAO DICH", "NOI DUNG", "NOI DUNG THANH TOAN", "NOI DUNG CHUYEN KHOAN", "DIEN GIAI")
SCORE_EXACT = 1.0
SCORE_CONTAINS = 0.9
FUZZY_THRESHOLD = 0.85
FUZZY_WEIGHT = 0.9


@dataclass(frozen=True, slots=True)
class HeaderRule:
    field: str
    exact: tuple[str, ...] = ()
    contains: tuple[str, ...] = ()

    def score(self, key: str) -> float:
        if key in self.exact:
            return SCORE_EXACT
        if any(token in key for token in self.contains):
            return SCORE_CONTAINS
        return 0.0

    def matches(self, key: str) -> bool:
        return self.score(key) > 0


# Thứ tự quan trọng: luật cụ thể (VNI, Times New Roman, chuyển khoản) đứng trước luật chung.
EMPLOYEE_LIST_RULES: tuple[HeaderRule, ...] = (
    HeaderRule("full_name_vni", contains=("VNI",)),
    HeaderRule("full_name_unicode", contains=("TIMES NEW ROMAN", "UNICODE")),
    HeaderRule("transfer_name_ascii", contains=TRANSFER_NAME_TOKENS),
    HeaderRule("employee_id", exact=EMPLOYEE_ID_HEADERS),
    HeaderRule("bank_account", exact=ACCOUNT_HEADERS),
    HeaderRule("bank_code", exact=BANK_CODE_HEADERS),
    HeaderRule("bank_name", exact=("TEN NGAN HANG", "NGAN HANG")),
    HeaderRule("branch_name", contains=("CHI NHANH",)),
    HeaderRule("full_name_unicode", exact=PERSON_NAME_HEADERS),
    HeaderRule("department", exact=("BO PHAN", "PHONG BAN", "TO")),
)

PAYROLL_RULES: tuple[HeaderRule, ...] = (
    HeaderRule("transfer_name_ascii", contains=TRANSFER_NAME_TOKENS),
    HeaderRule("employee_id", exact=EMPLOYEE_ID_HEADERS),
    HeaderRule("raw_name", exact=PERSON_NAME_HEADERS),
    HeaderRule("bank_account", exact=ACCOUNT_HEADERS),
)

# Nguồn chi (Bảng lương HLCK / Bảng tạm ứng). "Tạm ứng" đơn lẻ KHÔNG phải cột tiền chi
# (trên HLCK đó là khoản khấu trừ) nên không có trong từ điển.
SOURCE_RULES: tuple[HeaderRule, ...] = (
    HeaderRule("transfer_name_ascii", contains=TRANSFER_NAME_TOKENS),
    HeaderRule("employee_id", exact=EMPLOYEE_ID_HEADERS),
    HeaderRule("raw_name", exact=PERSON_NAME_HEADERS),
    HeaderRule("bank_account", exact=ACCOUNT_HEADERS),
    HeaderRule("amount", exact=AMOUNT_HEADERS, contains=("CHUYEN KHOAN",)),
)

# File NH đích: TUYỆT ĐỐI không có "SO THE" — trên mẫu Thông thường cột "Số thẻ" là số thẻ ATM,
# không phải mã nhân viên. Dòng trên file NH chỉ được định vị bằng Số tài khoản (R3).
BANK_TARGET_RULES: tuple[HeaderRule, ...] = (
    HeaderRule("bank_account", exact=ACCOUNT_HEADERS),
    HeaderRule("bank_code", exact=BANK_CODE_HEADERS),
    HeaderRule("beneficiary_name", exact=(
        "TEN NV", "TEN DON VI NHAN TIEN", "TEN NGUOI THU HUONG", "TEN NGUOI HUONG", "HO VA TEN", "HO TEN", "TEN",
    )),
    HeaderRule("amount", exact=("SO TIEN",)),
    HeaderRule("description", exact=DESCRIPTION_HEADERS, contains=("NOI DUNG",)),
)

#: Tiêu đề bị CẤM ánh xạ trên file NH đích (bẫy cột "Số thẻ" ATM).
BANK_FORBIDDEN_HEADERS = frozenset({"SO THE"})


def match_header(key: str, rules: Sequence[HeaderRule]) -> str | None:
    for rule in rules:
        if rule.matches(key):
            return rule.field
    return None


def rule_match_header(key: str, rules: Sequence[HeaderRule]) -> tuple[str, float] | None:
    """Luật đầu tiên khớp (theo thứ tự ưu tiên) kèm mức tin cậy 1.0 / 0.9."""
    for rule in rules:
        score = rule.score(key)
        if score > 0:
            return rule.field, score
    return None


def fuzzy_match_header(key: str, rules: Sequence[HeaderRule],
                       threshold: float = FUZZY_THRESHOLD) -> tuple[str, float] | None:
    """Khớp gần đúng với các từ đồng nghĩa nguyên văn (``difflib``), chỉ nhận tỷ lệ ≥ ngưỡng."""
    if len(key) < 3:
        return None
    best: tuple[str, float] | None = None
    for rule in rules:
        for synonym in rule.exact:
            ratio = SequenceMatcher(None, key, synonym).ratio()
            if ratio >= threshold and (best is None or ratio > best[1]):
                best = (rule.field, ratio)
    return (best[0], round(best[1] * FUZZY_WEIGHT, 4)) if best else None


def map_header_row(grid: SheetGrid, row: int, rules: Sequence[HeaderRule]) -> dict[str, int]:
    """``{field: cột_1_based}`` của 1 dòng; nếu 2 cột cùng khớp 1 field, lấy cột bên trái."""
    column_map: dict[str, int] = {}
    for col in range(1, grid.n_cols + 1):
        key = header_key(grid.value(row, col))
        if not key:
            continue
        field_name = match_header(key, rules)
        if field_name and field_name not in column_map:
            column_map[field_name] = col
    return column_map


def find_header_row(
    grid: SheetGrid, rules: Sequence[HeaderRule], required: frozenset[str], max_scan_rows: int = 30
) -> tuple[int, dict[str, int]] | None:
    """Dòng tiêu đề đầu tiên chứa đủ các field bắt buộc, hoặc ``None``."""
    for row in range(1, min(grid.n_rows, max_scan_rows) + 1):
        column_map = map_header_row(grid, row, rules)
        if required <= column_map.keys():
            return row, column_map
    return None
