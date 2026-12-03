"""Bản sao "gọn" TRONG BỘ NHỚ của file ``.xlsx`` để đọc giá trị tức thì.

File Tạm ứng thực tế: ``UsedRange`` phình ``A1:XEX142`` với 591.376 thẻ ô rỗng chỉ mang định dạng
(13 MB XML) và 9.393 vùng gộp ô — openpyxl mất 15–30 giây để dựng đối tượng & định dạng cho chúng.

Hai phép biến đổi KHÔNG làm thay đổi giá trị nào:
1. Xóa thẻ ``<c>`` tự đóng / rỗng: theo OOXML, ô có giá trị luôn có phần tử con (``<v>``, ``<f>``, ``<is>``).
2. Tách khối ``<mergeCells>`` ra danh sách tọa độ riêng; ``excel_reader`` tự xóa giá trị ở các ô
   không phải ô gốc của vùng gộp (đúng hành vi hiển thị của Excel / openpyxl).

File gốc trên đĩa không bao giờ bị sửa: kết quả là ``bytes`` của 1 file zip mới trong RAM.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl.utils.cell import range_boundaries

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

# ``<c\s`` bắt buộc khoảng trắng sau "c" → không khớp ``<col>``, ``<cfRule>``, ``<cols>``...
_EMPTY_CELL_PATTERNS = (
    re.compile(rb"<c\s[^<>]*/>"),  # <c r="H7" s="12"/>
    re.compile(rb"<c\s[^<>]*>\s*</c>"),  # <c r="H7" s="12"></c>
)
_MERGE_BLOCK = re.compile(rb"<mergeCells\b[^>]*?(?:/>|>.*?</mergeCells>)", re.S)
_MERGE_REF = re.compile(rb'<mergeCell\s[^>]*?ref="([^"]+)"')

MergedRange = tuple[int, int, int, int]  # (min_row, min_col, max_row, max_col), 1-based


@dataclass(frozen=True, slots=True)
class SlimWorkbook:
    data: bytes  # Nội dung zip đã làm gọn
    merged_ranges: dict[str, list[MergedRange]]  # Theo tên sheet


def sheet_xml_paths(archive: zipfile.ZipFile) -> dict[str, str]:
    """``{tên_sheet: đường_dẫn_xml_trong_zip}`` đọc từ ``workbook.xml`` + quan hệ."""
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target", "") for rel in rels.iter(f"{{{_NS_PKG_REL}}}Relationship")}
    paths: dict[str, str] = {}
    for sheet in workbook.iter(f"{{{NS_MAIN}}}sheet"):
        target = targets.get(sheet.get(f"{{{_NS_DOC_REL}}}id"))
        if not target:
            continue
        if target.startswith("/"):
            paths[sheet.get("name", "")] = target.lstrip("/")
        else:
            paths[sheet.get("name", "")] = posixpath.normpath(posixpath.join("xl", target))
    return paths


def strip_empty_cells(xml: bytes) -> bytes:
    for pattern in _EMPTY_CELL_PATTERNS:
        xml = pattern.sub(b"", xml)
    return xml


def extract_merged_ranges(xml: bytes) -> tuple[bytes, list[MergedRange]]:
    """Tách vùng gộp ô ra khỏi XML sheet. Trả ``(xml_không_còn_mergeCells, danh_sách_vùng)``."""
    ranges: list[MergedRange] = []
    for block in _MERGE_BLOCK.findall(xml):
        for ref in _MERGE_REF.findall(block):
            min_col, min_row, max_col, max_row = range_boundaries(ref.decode("ascii"))
            if min_col and min_row and max_col and max_row:
                ranges.append((min_row, min_col, max_row, max_col))
    return _MERGE_BLOCK.sub(b"", xml), ranges


def slim_xlsx(path: Path) -> SlimWorkbook:
    """Đọc ``path`` và dựng bản sao gọn (không nén lại để nhanh) + danh sách vùng gộp theo sheet."""
    output = io.BytesIO()
    merged_by_path: dict[str, list[MergedRange]] = {}
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as target:
        name_by_path = {xml_path: name for name, xml_path in sheet_xml_paths(source).items()}
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename in name_by_path:
                data, merged_by_path[info.filename] = extract_merged_ranges(strip_empty_cells(data))
            target.writestr(info.filename, data)
    merged = {name_by_path[xml_path]: ranges for xml_path, ranges in merged_by_path.items()}
    return SlimWorkbook(output.getvalue(), merged)
