"""Tọa độ cố định của sheet ``B_CC+OT`` (theo ``docs/BCCOT_FORMULA_MAP.md``) + whitelist vùng ghi."""

from __future__ import annotations

from core.models import WriteZone

SHEET_NAME_DEFAULT = "B_CC+OT"
YEAR_CELL = (2, 3)  # C2
MONTH_CELL = (3, 3)  # C3
DAY_ROW = 4  # E4:AI4 = 1..31 (hằng số bảo vệ)
DATE_ROW = 5  # E5:AI5 = =DATE($C$2,$C$3,<col>4)
FIRST_EMP_ROW = 6
ROWS_PER_EMPLOYEE = 4
MAX_DAYS = 31
FIRST_DAY_COL = 5  # E
LAST_DAY_COL = FIRST_DAY_COL + MAX_DAYS - 1  # AI = 35
COL_ID, COL_NAME, COL_CA = 2, 3, 4  # B, C, D
COL_AJ, COL_AK, COL_AN, COL_AO = 36, 37, 40, 41
CA_LABELS: tuple[str, ...] = ("Ca 1", "Ca 2", "Ca 3", "Ca 4")
#: Ký hiệu chấm công Ca 1 (theo công thức AJ: X + L + N/2). Giữ "L" CHỈ để đọc/mô phỏng an toàn file cũ đã có sẵn "L".
ATTENDANCE_TOKENS: dict[str, float] = {"X": 1.0, "L": 1.0, "N": 0.5}


def col_letter(col: int) -> str:
    if col < 1:
        raise ValueError(f"Cột không hợp lệ: {col}")
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def col_index(letters: str) -> int:
    result = 0
    for char in letters.upper():
        if not "A" <= char <= "Z":
            raise ValueError(f"Tên cột không hợp lệ: {letters!r}")
        result = result * 26 + ord(char) - 64
    return result


def day_col(day: int) -> int:
    if not 1 <= day <= MAX_DAYS:
        raise ValueError(f"Ngày ngoài 1..31: {day}")
    return FIRST_DAY_COL + day - 1


def col_day(col: int) -> int | None:
    """Ngày (1..31) của cột chấm công, ``None`` nếu ngoài vùng E..AI."""
    return col - FIRST_DAY_COL + 1 if FIRST_DAY_COL <= col <= LAST_DAY_COL else None


def normalized_date_formula(col: int) -> str:
    """Công thức chuẩn hóa đã duyệt cho hàng 5 (M1 — Quyết định số 2)."""
    return f"=DATE($C$2,$C$3,{col_letter(col)}{DAY_ROW})"


def cell_ref(row: int, col: int) -> str:
    return f"{col_letter(col)}{row}"


def build_write_zones(sheet_name: str, last_row: int) -> list[WriteZone]:
    """Whitelist cứng: C2:C3 (giá trị), E5:AI5 (công thức chuẩn hóa), E6:AI<last_row> (ô chấm công)."""
    return [
        WriteZone(sheet_name, YEAR_CELL[0], MONTH_CELL[0], YEAR_CELL[1], MONTH_CELL[1]),
        WriteZone(sheet_name, DATE_ROW, DATE_ROW, FIRST_DAY_COL, LAST_DAY_COL, allow_formula=True),
        WriteZone(sheet_name, FIRST_EMP_ROW, last_row, FIRST_DAY_COL, LAST_DAY_COL),
    ]


def in_input_zone(row: int, col: int, last_row: int) -> bool:
    return FIRST_EMP_ROW <= row <= last_row and FIRST_DAY_COL <= col <= LAST_DAY_COL
