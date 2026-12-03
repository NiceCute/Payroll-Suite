"""Hợp đồng dữ liệu phân hệ Chấm công ``B_CC+OT`` (không phụ thuộc Excel/GUI)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from core.formula_snapshot import FormulaSnapshot
from core.i18n_catalog import tr

#: Một khối 4 dòng × 31 ngày: ``grid[ca_index][day - 1]`` (None = trống, "X"/"N", Decimal công lẻ Ca 1 hoặc giờ tăng ca).
DayGrid = list[list[Any]]


class OtMode(str, Enum):
    AUTO_DISTRIBUTE = "AUTO_DISTRIBUTE"  # Mặc định: rải đều hợp lệ (Ca 2 ≤ 4h/ngày)
    LEAVE_BLANK = "LEAVE_BLANK"  # Để trống Ca 2..Ca 4 cho kế toán gõ tay


class KeepCell:
    """Giá trị đặc biệt: GIỮ NGUYÊN ô hiện tại (NV không có trong bảng lương — không tự quyết định)."""

    _instance: KeepCell | None = None

    def __new__(cls) -> KeepCell:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "KEEP"


KEEP = KeepCell()

# Phương án xử lý tường minh khi đổi kỳ C2/C3 mà NV không có trong bảng lương đối chiếu (A-14).
MISSING_REF_KEEP = "KEEP"
MISSING_REF_CLEAR = "CLEAR"
MISSING_REF_ALLOWED_ACTIONS: tuple[str, ...] = (MISSING_REF_KEEP, MISSING_REF_CLEAR)

# Mã cờ cảnh báo trên Preview (nhãn hiển thị qua i18n: ``timesheet.flag.<CODE>``).
FLAG_DAYS_SHORTFALL = "DAYS_SHORTFALL"  # Ngày công vượt số ngày có thể chấm trong tháng
FLAG_OT_CAP_EXCEEDED = "OT_CAP_EXCEEDED"  # Giờ tăng ca vượt mức tối đa mỗi ngày
FLAG_OT_LEFT_BLANK = "OT_LEFT_BLANK"  # Chế độ LEAVE_BLANK — kế toán tự nhập
FLAG_SHORT_SUM_FORMULA = "SHORT_SUM_FORMULA"  # Công thức tổng (AJ/AK) không phủ đủ E:AI (VD AK291)
FLAG_MISSING_TOTAL_FORMULA = "MISSING_TOTAL_FORMULA"  # Thiếu công thức AJ ở dòng Ca 1
FLAG_NONSTANDARD_FORMULA = "NONSTANDARD_FORMULA"  # Công thức AJ/AK/AO lạ — không mô phỏng được
FLAG_NOT_IN_REFERENCE = "NOT_IN_REFERENCE"  # Không tìm thấy NV trong sheet đối chiếu (AN lỗi/rỗng)
FLAG_AN_REF_MISMATCH = "AN_REF_MISMATCH"  # Giá trị AN khác giá trị đọc trực tiếp sheet đối chiếu
FLAG_DIFF_NONZERO = "DIFF_NONZERO"  # Chênh lệch dự kiến khác 0 → tô vàng
FLAG_MANUAL_EDIT = "MANUAL_EDIT"  # Kế toán đã chỉnh tay trên Preview
FLAG_CA4_ON_WORKDAY = "CA4_ON_WORKDAY"  # Kế toán nhập Ca 4 (giờ CN/lễ) vào ngày làm việc thường (A-21)


@dataclass(frozen=True, slots=True)
class BccotOptions:
    ot_mode: OtMode = OtMode.AUTO_DISTRIBUTE
    ca2_daily_cap: Decimal = Decimal("4")  # Giới hạn Ca 2 (ghi chú AO1 "Mỗi ngày tối đa 4h*1.5")
    ca3_daily_cap: Decimal = Decimal("4")
    ca4_daily_cap: Decimal = Decimal("8")
    ot_chunk_hours: Decimal = Decimal("1")  # Lượng giờ mục tiêu mỗi ngày khi phân bổ
    holiday_mark: str = "X"  # Chuẩn file gốc: ngày lễ hưởng lương xuất "X" (KHÔNG xuất "L" ra Excel)

    def __post_init__(self) -> None:
        caps = (self.ca2_daily_cap, self.ca3_daily_cap, self.ca4_daily_cap)
        if any(Decimal(cap) <= 0 or Decimal(cap) > 24 for cap in caps):
            raise ValueError(tr("timesheet.err.invalid_cap"))
        if Decimal(self.ot_chunk_hours) <= 0:
            raise ValueError(tr("timesheet.err.invalid_chunk"))
        if self.holiday_mark != "X":
            raise ValueError(tr("timesheet.err.invalid_holiday_mark"))

    def cap_for(self, ca: int) -> Decimal:
        return {2: Decimal(self.ca2_daily_cap), 3: Decimal(self.ca3_daily_cap),
                4: Decimal(self.ca4_daily_cap)}[ca]


@dataclass(frozen=True, slots=True)
class ShiftRow:
    """Một dòng ca (Ca 1..Ca 4) của 1 nhân viên + thông tin công thức tổng đọc từ file."""

    ca: int  # 1..4
    row: int
    aj_formula: str
    aj_last_day: int | None  # Ngày cuối mà AJ cộng (31 = đủ E:AI); None = rỗng/lạ
    ak_formula: str
    ak_last_day: int | None
    an_value: Decimal | None  # Ngày công / giờ "BL main" (đã tính bởi Excel)
    an_error: str | None
    lookup_col: int | None  # Chỉ số cột VLOOKUP trong công thức AN (3, 6, 8, 10)
    reference_value: Decimal | None  # Đọc trực tiếp từ sheet đối chiếu (kiểm tra chéo AN)
    reference_money: Decimal | None  # Thành tiền tương ứng trên sheet đối chiếu
    ao_standard: bool  # AO == =AN-AJ-AK
    current_ao: Any


@dataclass(frozen=True, slots=True)
class EmployeeBlock:
    index: int  # 0-based thứ tự khối
    first_row: int
    employee_id: str
    raw_id: Any
    name: str
    shifts: tuple[ShiftRow, ShiftRow, ShiftRow, ShiftRow]
    reference_row: int | None
    raw_name: str = ""  # Tên gốc trước chuyển đổi VNI → Unicode (phục vụ cài đặt vni_preview, A-29)


@dataclass(frozen=True, slots=True)
class ParseWarning:
    code: str
    row: int
    detail: str


@dataclass(slots=True)
class BccotWorkbookState:
    path: Path
    sha256: str
    sheet_name: str
    year: int
    month: int
    last_row: int
    row5_formulas: tuple[str, ...]
    reference_sheet: str
    reference_bounds: tuple[int, int, int, int]  # (dòng đầu, cột đầu, dòng cuối, cột cuối) của VLOOKUP
    employees: list[EmployeeBlock]
    warnings: list[ParseWarning]
    snapshot: FormulaSnapshot

    def formula_at(self, row: int, col: int) -> str:
        return self.snapshot.sheet(self.sheet_name).formula(row, col)

    @property
    def row5_needs_normalization(self) -> bool:
        from core.timesheet.bccot_layout import FIRST_DAY_COL, normalized_date_formula

        return any(text != normalized_date_formula(FIRST_DAY_COL + i) for i, text in enumerate(self.row5_formulas))


@dataclass(slots=True)
class BccotPreviewRow:
    emp_index: int
    employee_id: str
    name: str
    ca: int
    row: int
    target: Decimal | None  # Giá trị cột AN (Ngày/Giờ BL main)
    planned: Decimal | None  # AJ + AK dự kiến sau khi ghi
    diff: Decimal | None  # Chênh lệch dự kiến (AO)
    money_reference: Decimal | None  # Thành tiền tương ứng trên sheet đối chiếu
    days: tuple[Any, ...]
    flags: list[str] = field(default_factory=list)
    raw_name: str = ""  # Tên gốc trước chuyển đổi VNI (A-29)

    @property
    def highlight(self) -> bool:
        """Tô vàng: chênh lệch ≠ 0 hoặc không tính được."""
        return FLAG_DIFF_NONZERO in self.flags or FLAG_NOT_IN_REFERENCE in self.flags


@dataclass(slots=True)
class BccotExpectation:
    """Mọi điều hậu kiểm phải thấy sau khi ghi (dùng bởi ``verifier.verify_bccot_in_place``)."""

    sheet_name: str
    year: int
    month: int
    last_row: int
    expected_cells: dict[tuple[int, int], Any]  # Ô thuộc WritePlan → giá trị/công thức mới
    expected_totals: dict[tuple[int, int], float]  # (dòng, cột AJ/AK/AO) → giá trị Excel phải tính ra
    reference_sheet: str
    reference_bounds: tuple[int, int, int, int]
    formulas_removed: int = 0
    formulas_added: int = 0
