"""Phát hiện sheet bị khóa (``PROTECT``) trong file ``.xls`` (BIFF8).

``xlrd`` không công bố trạng thái bảo vệ sheet, nên module tự đọc bản ghi ``PROTECT`` (0x0012)
trong từng substream của sheet. Chỉ ĐỌC, không bao giờ ghi file.
"""

from __future__ import annotations

import io
import struct
from collections.abc import Iterator
from pathlib import Path

from xlrd import compdoc

from core.logger import get_logger

_log = get_logger(__name__)

_BOF = 0x0809
_EOF = 0x000A
_BOUNDSHEET = 0x0085
_PROTECT = 0x0012


def _iter_records(stream: bytes, pos: int) -> Iterator[tuple[int, bytes]]:
    while pos + 4 <= len(stream):
        record_id, length = struct.unpack_from("<HH", stream, pos)
        yield record_id, stream[pos + 4 : pos + 4 + length]
        pos += 4 + length


def _read_boundsheets(stream: bytes) -> list[tuple[str, int]]:
    sheets: list[tuple[str, int]] = []
    for record_id, data in _iter_records(stream, 0):
        if record_id == _BOUNDSHEET and len(data) >= 8:
            (offset,) = struct.unpack_from("<I", data, 0)
            char_count, flags = data[6], data[7]
            if flags & 0x01:
                name = data[8 : 8 + 2 * char_count].decode("utf-16-le")
            else:
                name = data[8 : 8 + char_count].decode("latin-1")
            sheets.append((name, offset))
        elif record_id == _EOF:
            break
    return sheets


def _sheet_has_protect(stream: bytes, offset: int) -> bool:
    depth = 0
    for record_id, data in _iter_records(stream, offset):
        if record_id == _BOF:
            depth += 1
        elif record_id == _EOF:
            depth -= 1
            if depth <= 0:
                return False
        elif record_id == _PROTECT and depth == 1 and len(data) >= 2:
            if struct.unpack_from("<H", data, 0)[0] == 1:
                return True
    return False


def read_xls_protected_sheets(path: Path) -> dict[str, bool]:
    """Trả về ``{tên_sheet: có_bị_khóa}``; lỗi phân tích → ``{}`` (kèm cảnh báo trong log)."""
    try:
        data = Path(path).read_bytes()
        if data[:8] != compdoc.SIGNATURE:
            return {}
        doc = compdoc.CompDoc(data, logfile=io.StringIO())
        stream = doc.get_named_stream("Workbook") or doc.get_named_stream("Book")
        if not stream:
            return {}
        return {name: _sheet_has_protect(stream, offset) for name, offset in _read_boundsheets(stream)}
    except Exception as exc:  # noqa: BLE001 — chỉ là thông tin bổ trợ, không chặn việc đọc dữ liệu
        _log.warning("Không đọc được trạng thái khóa sheet của %s: %s", Path(path).name, exc)
        return {}
