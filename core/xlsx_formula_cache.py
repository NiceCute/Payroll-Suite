"""Phát hiện ô công thức CHƯA có giá trị tính sẵn (cache) trong file ``.xlsx``.

``openpyxl`` (``data_only=True``) trả ``None`` cho cả ô công thức chưa tính lẫn ô có kết quả rỗng,
nên module đọc thẳng XML của sheet: ô có ``<f>`` mà không có ``<v>`` (hoặc ``<v>`` rỗng nhưng
không phải kiểu chuỗi ``t="str"``) là ô chưa được Excel tính.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import BinaryIO
from xml.etree import ElementTree as ET

from core.xlsx_slim import NS_MAIN, sheet_xml_paths

_TAG_CELL = f"{{{NS_MAIN}}}c"
_TAG_ROW = f"{{{NS_MAIN}}}row"
_TAG_FORMULA = f"{{{NS_MAIN}}}f"
_TAG_VALUE = f"{{{NS_MAIN}}}v"


def find_uncached_formula_cells(source: Path | BinaryIO, sheet_name: str) -> list[str]:
    """Danh sách tọa độ (``"P7"``) các ô công thức chưa có giá trị cache trên sheet.

    ``source``: đường dẫn file ``.xlsx`` hoặc luồng nhị phân (ví dụ bản sao gọn trong RAM).
    """
    with zipfile.ZipFile(source) as archive:
        xml_path = sheet_xml_paths(archive).get(sheet_name)
        if xml_path is None:
            return []
        uncached: list[str] = []
        with archive.open(xml_path) as handle:
            for _event, element in ET.iterparse(handle, events=("end",)):
                if element.tag == _TAG_CELL:
                    if element.find(_TAG_FORMULA) is not None:
                        value = element.find(_TAG_VALUE)
                        has_cache = value is not None and (bool(value.text) or element.get("t") == "str")
                        if not has_cache:
                            uncached.append(element.get("r", "?"))
                    element.clear()
                elif element.tag == _TAG_ROW:
                    element.clear()
        return uncached
