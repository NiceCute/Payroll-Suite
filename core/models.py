"""Mô hình dữ liệu lõi (Data Contracts) — theo ``docs/PLAN.md`` Mục 2.1.

Tầng ``core/`` tuyệt đối không import PySide6. Mọi định danh (``employee_id``, ``bank_account``,
``bank_code``) là ``str``; mọi số tiền là ``Decimal``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from core.i18n_catalog import tr


class WritePolicy(str, Enum):
    NEW_FILE = "NEW_FILE"  # Chi hộ lương ACB / Ngoài ACB (không bao giờ sửa file gốc)
    IN_PLACE_ATOMIC = "IN_PLACE_ATOMIC"  # Chấm công B_CC+OT (backup + ghi tại chỗ + rollback)


class BankType(str, Enum):
    ACB = "ACB"
    THONG_THUONG = "THONG_THUONG"


class DisbursementMode(str, Enum):
    MONTHLY_SALARY = "MONTHLY_SALARY"  # Bảng lương tháng (HLCK)
    SALARY_ADVANCE = "SALARY_ADVANCE"  # Bảng tạm ứng (không có cột STK)


class ExceptionCode(str, Enum):
    X1_NEW_EMPLOYEE = "X1"
    X2_ACCOUNT_MISMATCH = "X2"
    X3_MISSING_ACCOUNT = "X3"
    X4_MISSING_IN_BANK_FILE = "X4"
    X5_MISSING_IN_PAYROLL = "X5"
    X6_NAME_MISMATCH = "X6"
    X7_INVALID_AMOUNT = "X7"
    X8_DUPLICATE_KEY = "X8"  # HARD BLOCKER
    X9_PERIOD_CONFLICT = "X9"
    X10_BANK_RULE_VIOLATION = "X10"


class ExceptionSeverity(str, Enum):
    WARNING = "WARNING"
    ERROR = "ERROR"
    BLOCKER = "BLOCKER"  # Không thể bỏ qua (X8)


class X5ResolutionAction(str, Enum):
    SKIP_ROW = "SKIP"  # Bỏ qua
    KEEP_ORIGINAL = "KEEP"  # Giữ nguyên
    SET_ZERO = "SET_ZERO"  # Đặt 0
    CLEAR_VALUE = "CLEAR"  # Xóa giá trị


#: Đúng 4 phương án X5 — thứ tự hiển thị cố định, KHÔNG có phương án mặc định.
X5_ALLOWED_ACTIONS: tuple[str, ...] = tuple(action.value for action in X5ResolutionAction)


class ResolutionAction(str, Enum):
    """Toàn bộ phương án người dùng có thể chọn cho ngoại lệ (X5 dùng đúng 4 giá trị đầu)."""

    SKIP = "SKIP"  # Bỏ qua (không ghi dòng này)
    KEEP = "KEEP"  # Giữ nguyên (chỉ X5)
    SET_ZERO = "SET_ZERO"  # Đặt 0 (chỉ X5)
    CLEAR = "CLEAR"  # Xóa giá trị (chỉ X5)
    CONFIRM = "CONFIRM"  # Xác nhận vẫn ghi (X1/X2/X6/X9)
    FIX = "FIX"  # Sửa theo chuẩn ngân hàng (X10 tên thụ hưởng)


@dataclass(slots=True)
class Employee:
    employee_id: str  # Khóa chính (chuỗi, giữ số 0 đầu & "4/7/2012")
    full_name_unicode: str  # Họ tên tiếng Việt Unicode (NFC)
    full_name_vni: str = ""  # Họ tên gốc VNI-Windows (nếu có)
    transfer_name_ascii: str = ""  # IN HOA không dấu, không khoảng trắng thừa
    bank_account: str = ""  # Số TK dạng chuỗi
    bank_code: str = ""  # Mã NH dạng chuỗi (rỗng nếu ACB)
    bank_name: str = ""
    branch_name: str = ""
    target_bank_type: BankType | None = None
    department: str = ""
    is_active: bool = True


@dataclass(slots=True)
class SourceRecord:
    row_index: int  # Dòng thực tế trên Excel (1-based)
    employee_id: str
    raw_name: str
    normalized_name_unicode: str
    raw_amount: Any
    amount: Decimal | None  # None nếu không hợp lệ -> X7
    source_bank_account: str = ""  # Rỗng đối với file Tạm ứng
    source_ascii_name: str = ""
    amount_error: str | None = None  # Mã lỗi chi tiết (AMOUNT_TOO_LARGE, AMOUNT_FRACTIONAL...)


@dataclass(slots=True)
class TargetBankRow:
    bank_type: BankType
    file_path: Path
    sheet_name: str
    row_index: int  # 1-based
    beneficiary_name: str
    bank_account: str  # Khóa định vị dòng trên file NH (R3)
    bank_code: str
    current_amount: Any
    current_description: str


@dataclass(slots=True)
class ExceptionItem:
    """Một ngoại lệ cần người dùng xử lý tường minh.

    Luật bất khả xâm phạm: khi khởi tạo LUÔN ``selected_action=None`` và ``resolved=False``
    (cấm chọn sẵn). Chỉ ``resolve()`` — được gọi khi người dùng chủ động chọn — mới đổi trạng thái.
    """

    exception_id: str
    code: ExceptionCode
    severity: ExceptionSeverity
    source_ref: str
    employee_id: str
    bank_account: str
    display_name: str
    message_key: str  # Khóa i18n
    message_params: dict[str, Any]
    allowed_actions: list[str]
    selected_action: str | None = None
    resolved: bool = False

    def __post_init__(self) -> None:
        if self.selected_action is not None or self.resolved:
            raise ValueError(tr("exception.err.must_be_unresolved", exception_id=self.exception_id))
        if self.code is ExceptionCode.X8_DUPLICATE_KEY and self.severity is not ExceptionSeverity.BLOCKER:
            raise ValueError(tr("exception.err.x8_must_block", exception_id=self.exception_id))
        self.allowed_actions = list(self.allowed_actions)

    @property
    def is_blocker(self) -> bool:
        return self.severity is ExceptionSeverity.BLOCKER

    def resolve(self, action: str) -> None:
        """Ghi nhận lựa chọn TƯỜNG MINH của người dùng."""
        if self.is_blocker:
            raise ValueError(tr("exception.err.blocked_no_skip", exception_id=self.exception_id))
        if action not in self.allowed_actions:
            raise ValueError(
                tr("exception.err.invalid_action", exception_id=self.exception_id, action=action,
                   allowed=", ".join(self.allowed_actions)),
            )
        self.selected_action = action
        self.resolved = True

    def reset(self) -> None:
        self.selected_action = None
        self.resolved = False

    def is_resolved(self) -> bool:
        return (
            not self.is_blocker
            and self.resolved
            and self.selected_action is not None
            and self.selected_action in self.allowed_actions
        )


@dataclass(slots=True)
class WriteCellOp:
    sheet_name: str
    row: int  # 1-based
    col: int  # 1-based
    expected_old_value: Any
    new_value: Any  # int | float | str | None (không bao giờ ghi công thức ở luồng NH)
    number_format: str | None = None
    anchor: tuple[int, str] | None = None  # (cột STK 1-based, STK chuẩn hóa) — chống ghi nhầm dòng (A-02)


@dataclass(frozen=True, slots=True)
class ExcludedSourceRow:
    """Dòng nguồn có số tiền khác 0 nhưng bị bộ trích xuất loại trước khi thành ``SourceRecord`` (A-07)."""

    row_index: int
    raw_employee_id: str
    display_name: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class WriteZone:
    """Vùng tọa độ được phép ghi (whitelist cứng cho ``IN_PLACE_ATOMIC``), 1-based, gồm cả 2 biên."""

    sheet_name: str
    first_row: int
    last_row: int
    first_col: int
    last_col: int
    allow_formula: bool = False  # Chỉ True cho vùng công thức đã duyệt (E5:AI5 chuẩn hóa $C$2)

    def contains(self, sheet_name: str, row: int, col: int) -> bool:
        return (sheet_name == self.sheet_name and self.first_row <= row <= self.last_row
                and self.first_col <= col <= self.last_col)


@dataclass(slots=True)
class WritePlan:
    policy: WritePolicy
    source_template_path: Path
    target_output_path: Path  # File mới (NEW_FILE) hoặc chính file làm việc (IN_PLACE_ATOMIC)
    backup_path: Path | None
    ops: list[WriteCellOp]
    protected_sheets: list[str] = field(default_factory=list)
    allowed_zones: list[WriteZone] = field(default_factory=list)  # Bắt buộc với IN_PLACE_ATOMIC
    expected_source_sha256: str | None = None  # SHA-256 file lúc Phân tích (file đổi → hủy ghi)


@dataclass(slots=True)
class ReconciliationSession:
    mode: DisbursementMode
    period_month: int
    period_year: int
    source_records: list[SourceRecord]
    exceptions: list[ExceptionItem]
    plans: dict[str, WritePlan]  # Khóa = target_id ("ACB-1", "THONG_THUONG-1"...) — hỗ trợ 1..n file NH
    total_valid_source_amount: Decimal
    total_planned_write_amount: Decimal
    total_skipped_exception_amount: Decimal
    source_independent_total: Decimal | None = None
    source_grand_total: Decimal | None = None
    x7_numeric_total: Decimal = Decimal(0)
    excluded_source_rows: list[ExcludedSourceRow] = field(default_factory=list)

    def unresolved_exceptions(self) -> list[ExceptionItem]:
        return [item for item in self.exceptions if not item.is_resolved()]

    def can_execute(self) -> tuple[bool, list[str]]:
        """Single Source of Truth cho nút Execute: ``(được_ghi, lý_do_chặn[])``."""
        reasons: list[str] = []
        for item in self.exceptions:
            if item.is_blocker:
                reasons.append(f"BLOCKER:{item.code.value}:{item.exception_id}")
            elif not item.is_resolved():
                reasons.append(f"UNRESOLVED:{item.code.value}:{item.exception_id}")
        expected = self.total_planned_write_amount + self.total_skipped_exception_amount
        if self.total_valid_source_amount != expected:
            reasons.append("R9_UNBALANCED")
        accounted = self.total_valid_source_amount + self.x7_numeric_total
        if self.excluded_source_rows or (
            self.source_independent_total is not None and self.source_independent_total != accounted
        ) or (self.source_grand_total is not None and self.source_grand_total != accounted):
            reasons.append("R9_SOURCE_TOTAL")
        return (not reasons, reasons)


@dataclass(slots=True)
class SheetMeta:
    """Thông tin 1 sheet sau khi quét (kích thước đã cắt đuôi dòng/cột rỗng)."""

    name: str  # Tên gốc (dùng để mở lại sheet)
    normalized_name: str  # Tên đã chuẩn hóa NFC
    index: int  # 0-based
    is_hidden: bool
    is_very_hidden: bool
    is_protected: bool
    is_instruction: bool  # Sheet "Hướng dẫn nhập liệu"
    n_rows: int
    n_cols: int


@dataclass(slots=True)
class SheetGrid:
    """Lưới giá trị của 1 sheet, luôn bắt đầu từ ô A1 (tọa độ trùng Excel, 1-based)."""

    file_path: Path
    sheet_name: str
    rows: list[list[Any]]
    error_cells: dict[str, str] = field(default_factory=dict)  # "P7" -> "#REF!"
    uncached_formula_cells: list[str] = field(default_factory=list)

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return max((len(row) for row in self.rows), default=0)

    def value(self, row: int, col: int) -> Any:
        """Giá trị ô (1-based); ngoài vùng dữ liệu trả về ``None``."""
        if row < 1 or col < 1 or row > len(self.rows):
            return None
        cells = self.rows[row - 1]
        return cells[col - 1] if col <= len(cells) else None
