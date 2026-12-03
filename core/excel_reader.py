"""Đọc thống nhất ``.xlsx`` (openpyxl, ``data_only=True``) và ``.xls`` (xlrd) — CHỈ ĐỌC.

- Tự cắt đuôi dòng/cột rỗng (``UsedRange`` phình tới ``XEX`` 16.378 cột) — chỉ duyệt ô thật sự lưu.
- Báo lỗi rõ ràng nếu ô công thức chưa có giá trị cache (file chưa từng được Excel tính lại).
- Phát hiện sheet ẩn / rất ẩn, sheet "Hướng dẫn nhập liệu" và sheet bị khóa.
- Lưới luôn bắt đầu từ ``A1`` nên tọa độ (1-based) trùng khớp Excel.
"""

from __future__ import annotations

import io
import struct
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import openpyxl
import xlrd
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.worksheet import Worksheet

from core.logger import get_logger
from core.models import SheetGrid, SheetMeta
from core.normalize import header_key, normalize_nfc
from core.xls_protection import read_xls_protected_sheets
from core.xlsx_formula_cache import find_uncached_formula_cells
from core.xlsx_slim import MergedRange, SlimWorkbook, slim_xlsx

_log = get_logger(__name__)

XLSX_SUFFIXES = frozenset({".xlsx", ".xlsm"})
XLS_SUFFIXES = frozenset({".xls"})
EXCEL_ERROR_VALUES = frozenset(
    {"#REF!", "#NAME?", "#VALUE!", "#N/A", "#DIV/0!", "#NUM!", "#NULL!", "#SPILL!", "#CALC!", "#GETTING_DATA"}
)
INSTRUCTION_SHEET_KEYWORDS = ("HUONG DAN",)

Sparse = dict[tuple[int, int], Any]


class ExcelReadError(Exception):
    """Không đọc được file/sheet (sai định dạng, không tồn tại, bị khóa quyền đọc...)."""


class FormulaCacheMissingError(ExcelReadError):
    """Có ô công thức chưa được Excel tính sẵn giá trị → đọc tiếp sẽ ra số liệu SAI."""

    def __init__(self, path: Path, sheet_name: str, cells: list[str]) -> None:
        self.path = path
        self.sheet_name = sheet_name
        self.cells = cells
        preview = ", ".join(cells[:10]) + (" ..." if len(cells) > 10 else "")
        super().__init__(
            f"File '{path.name}', sheet '{sheet_name}': {len(cells)} ô công thức chưa có giá trị tính sẵn "
            f"({preview}). Hãy mở file bằng Excel, nhấn Ctrl+Alt+F9 rồi Lưu lại trước khi nạp."
        )


def is_instruction_sheet_name(name: str) -> bool:
    key = header_key(name)
    return any(keyword in key for keyword in INSTRUCTION_SHEET_KEYWORDS)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _check_path(path: Path) -> tuple[Path, str]:
    file_path = Path(path)
    if not file_path.is_file():
        raise ExcelReadError(f"Không tìm thấy file: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix not in XLSX_SUFFIXES | XLS_SUFFIXES:
        raise ExcelReadError(f"Định dạng '{suffix}' không được hỗ trợ (chỉ .xlsx, .xlsm, .xls): {file_path.name}")
    return file_path, suffix


def _extent(sparse: Sparse) -> tuple[int, int]:
    if not sparse:
        return 0, 0
    return max(row for row, _ in sparse), max(col for _, col in sparse)


def _dense_rows(sparse: Sparse) -> list[list[Any]]:
    n_rows, n_cols = _extent(sparse)
    rows: list[list[Any]] = [[None] * n_cols for _ in range(n_rows)]
    for (row, col), value in sparse.items():
        rows[row - 1][col - 1] = value
    return rows


def _error_cells(sparse: Sparse) -> dict[str, str]:
    return {
        f"{get_column_letter(col)}{row}": value
        for (row, col), value in sorted(sparse.items())
        if isinstance(value, str) and value.strip() in EXCEL_ERROR_VALUES
    }


def _resolve_sheet_name(available: list[str], requested: str) -> str:
    if requested in available:
        return requested
    target = normalize_nfc(requested).strip()
    matches = [name for name in available if normalize_nfc(name).strip() == target]
    if len(matches) == 1:
        return matches[0]
    raise ExcelReadError(f"Không tìm thấy sheet '{requested}'. Các sheet hiện có: {available}")


# ----------------------------------------------------------------------------- .xlsx
def _slim_copy(path: Path) -> SlimWorkbook:
    try:
        return slim_xlsx(path)
    except PermissionError as exc:
        raise ExcelReadError(f"File đang bị khóa hoặc không có quyền đọc: {path.name}") from exc
    except (zipfile.BadZipFile, ET.ParseError, KeyError, OSError, ValueError) as exc:
        raise ExcelReadError(f"File .xlsx hỏng hoặc sai định dạng: {path.name} ({exc})") from exc


def _open_xlsx(path: Path, slim: SlimWorkbook, data_only: bool) -> openpyxl.Workbook:
    try:
        return openpyxl.load_workbook(io.BytesIO(slim.data), data_only=data_only, keep_links=False)
    except (zipfile.BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise ExcelReadError(f"File .xlsx hỏng hoặc sai định dạng: {path.name} ({exc})") from exc


def _drop_merged_followers(sparse: Sparse, ranges: list[MergedRange]) -> Sparse:
    """Bỏ giá trị ở ô KHÔNG phải ô gốc (trên-trái) của vùng gộp — giống Excel/openpyxl."""
    if not ranges or not sparse:
        return sparse
    rows_with_data = {row for row, _ in sparse}
    by_row: dict[int, list[MergedRange]] = defaultdict(list)
    for merged in ranges:
        min_row, _, max_row, _ = merged
        if max_row - min_row + 1 <= len(rows_with_data):
            rows = (r for r in range(min_row, max_row + 1) if r in rows_with_data)
        else:
            rows = (r for r in rows_with_data if min_row <= r <= max_row)
        for row in rows:
            by_row[row].append(merged)

    def is_follower(row: int, col: int) -> bool:
        return any(
            min_col <= col <= max_col and (row, col) != (min_row, min_col)
            for min_row, min_col, _max_row, max_col in by_row.get(row, ())
        )

    return {key: value for key, value in sparse.items() if not is_follower(*key)}


def _xlsx_sparse(ws: Worksheet, ranges: list[MergedRange]) -> Sparse:
    # Bản sao gọn đã loại ô rỗng định dạng; ở đây chỉ duyệt các ô THỰC SỰ được lưu
    # (openpyxl 3.1 giữ trong ``_cells``) thay vì quét toàn bộ UsedRange phình (142 x 16.378 ô).
    stored = getattr(ws, "_cells", None)
    if stored is None:
        sparse = {(c.row, c.column): c.value for row in ws.iter_rows() for c in row if not _is_blank(c.value)}
    else:
        sparse = {key: cell.value for key, cell in stored.items() if not _is_blank(cell.value)}
    return _drop_merged_followers(sparse, ranges)


def _xlsx_metas(path: Path) -> list[SheetMeta]:
    slim = _slim_copy(path)
    workbook = _open_xlsx(path, slim, data_only=True)
    try:
        metas: list[SheetMeta] = []
        for index, ws in enumerate(workbook.worksheets):
            n_rows, n_cols = _extent(_xlsx_sparse(ws, slim.merged_ranges.get(ws.title, [])))
            state = ws.sheet_state
            metas.append(SheetMeta(
                name=ws.title, normalized_name=normalize_nfc(ws.title), index=index,
                is_hidden=state != "visible", is_very_hidden=state == "veryHidden",
                is_protected=bool(ws.protection.sheet), is_instruction=is_instruction_sheet_name(ws.title),
                n_rows=n_rows, n_cols=n_cols,
            ))
        return metas
    finally:
        workbook.close()


def _xlsx_grid(path: Path, sheet_name: str, data_only: bool, strict: bool) -> SheetGrid:
    slim = _slim_copy(path)
    workbook = _open_xlsx(path, slim, data_only=data_only)
    try:
        name = _resolve_sheet_name(workbook.sheetnames, sheet_name)
        ws = workbook[name]
        if not isinstance(ws, Worksheet):
            raise ExcelReadError(f"Sheet '{name}' không phải bảng tính dữ liệu (chartsheet)")
        sparse = _xlsx_sparse(ws, slim.merged_ranges.get(name, []))
    finally:
        workbook.close()
    uncached = find_uncached_formula_cells(io.BytesIO(slim.data), name) if data_only else []
    if uncached and strict:
        raise FormulaCacheMissingError(path, name, uncached)
    return SheetGrid(path, name, _dense_rows(sparse), _error_cells(sparse), uncached)



# ----------------------------------------------------------------------------- .xls
def _open_xls(path: Path) -> xlrd.book.Book:
    try:
        return xlrd.open_workbook(str(path), on_demand=True, logfile=io.StringIO())
    except PermissionError as exc:
        raise ExcelReadError(f"File đang bị khóa hoặc không có quyền đọc: {path.name}") from exc
    except (xlrd.XLRDError, xlrd.compdoc.CompDocError, OSError, struct.error, ValueError) as exc:
        raise ExcelReadError(f"File .xls hỏng hoặc sai định dạng: {path.name} ({exc})") from exc


def _xls_cell_value(book: xlrd.book.Book, cell_type: int, value: Any) -> Any:
    if cell_type == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate.xldate_as_datetime(value, book.datemode)
        except (ValueError, OverflowError, xlrd.xldate.XLDateError):
            return value
    if cell_type == xlrd.XL_CELL_BOOLEAN:
        return bool(value)
    if cell_type == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(value, "#ERR!")
    return value


def _xls_sparse(book: xlrd.book.Book, sheet: xlrd.sheet.Sheet) -> Sparse:
    sparse: Sparse = {}
    for row in range(sheet.nrows):
        for col, (cell_type, value) in enumerate(zip(sheet.row_types(row), sheet.row_values(row))):
            if cell_type in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) or _is_blank(value):
                continue
            sparse[(row + 1, col + 1)] = _xls_cell_value(book, cell_type, value)
    return sparse


def _xls_metas(path: Path) -> list[SheetMeta]:
    protected = read_xls_protected_sheets(path)
    book = _open_xls(path)
    try:
        metas: list[SheetMeta] = []
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            n_rows, n_cols = _extent(_xls_sparse(book, sheet))
            metas.append(SheetMeta(
                name=sheet.name, normalized_name=normalize_nfc(sheet.name), index=index,
                is_hidden=sheet.visibility != 0, is_very_hidden=sheet.visibility == 2,
                is_protected=protected.get(sheet.name, False), is_instruction=is_instruction_sheet_name(sheet.name),
                n_rows=n_rows, n_cols=n_cols,
            ))
        return metas
    finally:
        book.release_resources()


def _xls_grid(path: Path, sheet_name: str) -> SheetGrid:
    book = _open_xls(path)
    try:
        name = _resolve_sheet_name(book.sheet_names(), sheet_name)
        sparse = _xls_sparse(book, book.sheet_by_name(name))
    finally:
        book.release_resources()
    return SheetGrid(path, name, _dense_rows(sparse), _error_cells(sparse), [])


# ----------------------------------------------------------------------------- API công khai
def read_workbook_sheets(path: Path) -> list[SheetMeta]:
    """Liệt kê sheet kèm trạng thái ẩn / khóa / hướng dẫn và kích thước đã cắt đuôi rỗng."""
    file_path, suffix = _check_path(path)
    metas = _xlsx_metas(file_path) if suffix in XLSX_SUFFIXES else _xls_metas(file_path)
    _log.info("Quét %s: %d sheet", file_path.name, len(metas))
    return metas


def read_sheet_grid(
    path: Path, sheet_name: str, data_only: bool = True, strict_formula_cache: bool = True
) -> SheetGrid:
    """Đọc giá trị 1 sheet.

    ``.xls``: xlrd luôn trả giá trị đã tính sẵn (không đọc được công thức) nên ``data_only`` bị bỏ qua.
    ``.xlsx``: ``strict_formula_cache=True`` → ném ``FormulaCacheMissingError`` nếu có ô công thức
    chưa có cache; ``False`` → ghi danh sách vào ``SheetGrid.uncached_formula_cells``.
    """
    file_path, suffix = _check_path(path)
    if suffix in XLSX_SUFFIXES:
        grid = _xlsx_grid(file_path, sheet_name, data_only, strict_formula_cache)
    else:
        grid = _xls_grid(file_path, sheet_name)
    _log.info("Đọc %s / '%s': %d dòng x %d cột, %d ô lỗi", file_path.name, grid.sheet_name,
              grid.n_rows, grid.n_cols, len(grid.error_cells))
    return grid
