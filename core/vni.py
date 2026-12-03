"""Chuyển mã VNI-Windows → Unicode dựng sẵn (NFC) — 100% xác định, dựa trên bảng tra.

Nguyên lý: font VNI-Windows mã hóa chữ có dấu thành *chữ gốc ASCII + 1 ký tự dấu*
(ví dụ ``"eã"`` → ``"ễ"``, ``"aê"`` → ``"ă"``, ``"oå"`` → ``"ổ"``); riêng ``ô``(ơ), ``ö``(ư),
``ñ``(đ) và nhóm ``i/y`` có dấu (``í ì æ ó ò î``) là 1 ký tự đơn. Module dịch sang chữ gốc
+ dấu tổ hợp Unicode rồi gộp bằng ``NFC``.

Nhận diện VNI (vì cả VNI lẫn Unicode đều dùng ký tự Latin-1 như ``à á â ê ô``):
1. Có ký tự tiếng Việt Unicode riêng (``ă đ ơ ư ạ ả ấ ...``) → chắc chắn Unicode.
2. Có ký tự chỉ VNI mới dùng (``ñ ö ø å ä ë ï û ü æ î``) → chắc chắn VNI.
3. Có ký tự dấu "mồ côi" (đứng sau phụ âm, ví dụ ``"Lê"``, ``"Hà"``) → Unicode.
4. Có tín hiệu VNI mạnh (``"aê"``, ``"eâ"``, ``"eã"``, ...) → VNI.
5. Chỉ còn tín hiệu yếu (``"oà"`` trong ``"Hoàng"``, ``"ô"`` đơn) → mơ hồ: giữ nguyên, trừ khi
   cột được khai báo là cột VNI (``prefer_vni=True``).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_CIRC, _BREVE, _HORN = "\u0302", "\u0306", "\u031b"
_ACUTE, _GRAVE, _HOOK, _TILDE, _DOT = "\u0301", "\u0300", "\u0309", "\u0303", "\u0323"
_TONES = frozenset({_ACUTE, _GRAVE, _HOOK, _TILDE, _DOT})
_SHAPES = frozenset({_CIRC, _BREVE, _HORN})

_SHAPE_CIRC = "CIRC"  # Dấu mũ (â ê ô) — áp cho a/e/o
_SHAPE_BREVE = "BREVE"  # Dấu trăng (ă) — chỉ áp cho a
_SHAPE_TONE = "TONE"  # Chỉ dấu thanh — áp cho mọi nguyên âm

_STANDALONE_LOWER: dict[str, str] = {
    "ô": "o" + _HORN,  # ơ
    "ö": "u" + _HORN,  # ư
    "ñ": "đ",
    "í": "i" + _ACUTE,
    "ì": "i" + _GRAVE,
    "æ": "i" + _HOOK,
    "ó": "i" + _TILDE,
    "ò": "i" + _DOT,
    "î": "y" + _DOT,
}

_MARKERS_LOWER: dict[str, tuple[str, str]] = {
    "â": (_SHAPE_CIRC, _CIRC),
    "á": (_SHAPE_CIRC, _CIRC + _ACUTE),
    "à": (_SHAPE_CIRC, _CIRC + _GRAVE),
    "å": (_SHAPE_CIRC, _CIRC + _HOOK),
    "ã": (_SHAPE_CIRC, _CIRC + _TILDE),
    "ä": (_SHAPE_CIRC, _CIRC + _DOT),
    "ê": (_SHAPE_BREVE, _BREVE),
    "é": (_SHAPE_BREVE, _BREVE + _ACUTE),
    "è": (_SHAPE_BREVE, _BREVE + _GRAVE),
    "ú": (_SHAPE_BREVE, _BREVE + _HOOK),
    "ü": (_SHAPE_BREVE, _BREVE + _TILDE),
    "ë": (_SHAPE_BREVE, _BREVE + _DOT),
    "ù": (_SHAPE_TONE, _ACUTE),
    "ø": (_SHAPE_TONE, _GRAVE),
    "û": (_SHAPE_TONE, _HOOK),
    "õ": (_SHAPE_TONE, _TILDE),
    "ï": (_SHAPE_TONE, _DOT),
}


def _build_standalone() -> dict[str, str]:
    table = dict(_STANDALONE_LOWER)
    for key, value in _STANDALONE_LOWER.items():
        table[key.upper()] = value[0].upper() + value[1:]
    return table


def _build_markers() -> dict[str, tuple[str, str]]:
    table = dict(_MARKERS_LOWER)
    for key, value in _MARKERS_LOWER.items():
        table[key.upper()] = value
    return table


_STANDALONE: dict[str, str] = _build_standalone()
_MARKERS: dict[str, tuple[str, str]] = _build_markers()
_VNI_ONLY_CHARS = frozenset("ñöøåäëïûüæî" + "ñöøåäëïûüæî".upper())
_WEAK_CIRC_AFTER_O = frozenset("àáã")  # "oà/oá/oã" cũng xuất hiện trong Unicode (Hoàng, Hoá)
_VN_UNICODE_SPECIAL = frozenset({0x102, 0x103, 0x110, 0x111, 0x128, 0x129, 0x168, 0x169, 0x1A0, 0x1A1, 0x1AF, 0x1B0})


@dataclass(frozen=True, slots=True)
class VniAnalysis:
    converted: str  # Kết quả nếu coi chuỗi là VNI
    strong: int  # Số tín hiệu VNI mạnh
    weak: int  # Số tín hiệu mơ hồ
    orphans: int  # Ký tự dấu đứng sai vị trí (bằng chứng là Unicode)
    has_unicode_vietnamese: bool
    has_vni_only_chars: bool


def _is_vietnamese_unicode_char(ch: str) -> bool:
    code = ord(ch)
    return code in _VN_UNICODE_SPECIAL or 0x0300 <= code <= 0x036F or 0x1EA0 <= code <= 0x1EF9


def _can_apply(base: str, marks: str, shape: str) -> bool:
    low = base.lower()
    has_tone = any(mark in _TONES for mark in marks)
    has_shape = any(mark in _SHAPES for mark in marks)
    if shape == _SHAPE_CIRC:
        return low in ("a", "e", "o") and not has_shape and not has_tone
    if shape == _SHAPE_BREVE:
        return low == "a" and not has_shape and not has_tone
    return low in ("a", "e", "i", "o", "u", "y") and not has_tone


def analyze_vni(text: str) -> VniAnalysis:
    """Phân tích chuỗi theo bảng mã VNI-Windows (không quyết định, chỉ thống kê)."""
    clusters: list[list[str]] = []  # [chữ_gốc, dấu_tổ_hợp]
    strong = weak = orphans = 0
    for ch in text:
        standalone = _STANDALONE.get(ch)
        if standalone is not None:
            clusters.append([standalone[0], standalone[1:]])
            weak += 1
            continue
        marker = _MARKERS.get(ch)
        if marker is None:
            clusters.append([ch, ""])
            continue
        shape, marks = marker
        previous = clusters[-1] if clusters else None
        if previous is not None and _can_apply(previous[0], previous[1], shape):
            previous[1] += marks
            is_weak = shape == _SHAPE_CIRC and previous[0].lower() == "o" and ch.lower() in _WEAK_CIRC_AFTER_O
            if is_weak:
                weak += 1
            else:
                strong += 1
            continue
        orphans += 1
        clusters.append([ch, ""])
    converted = unicodedata.normalize("NFC", "".join(base + marks for base, marks in clusters))
    return VniAnalysis(
        converted=converted,
        strong=strong,
        weak=weak,
        orphans=orphans,
        has_unicode_vietnamese=any(_is_vietnamese_unicode_char(ch) for ch in text),
        has_vni_only_chars=any(ch in _VNI_ONLY_CHARS for ch in text),
    )


def _should_convert(analysis: VniAnalysis, prefer_vni: bool) -> bool:
    if analysis.has_unicode_vietnamese:
        return False
    if analysis.has_vni_only_chars:
        return True
    if analysis.orphans:
        return False
    if analysis.strong:
        return True
    return prefer_vni and analysis.weak > 0


def is_vni_encoded(text: str) -> bool:
    """``True`` nếu chuỗi chắc chắn là VNI-Windows (không tính trường hợp mơ hồ)."""
    return _should_convert(analyze_vni(unicodedata.normalize("NFC", text)), prefer_vni=False)


def is_encoding_ambiguous(text: str) -> bool:
    """``True`` nếu chuỗi chỉ có tín hiệu mơ hồ (vừa có thể là VNI vừa có thể là Unicode)."""
    analysis = analyze_vni(unicodedata.normalize("NFC", text))
    return (
        not analysis.has_unicode_vietnamese
        and not analysis.has_vni_only_chars
        and not analysis.orphans
        and not analysis.strong
        and analysis.weak > 0
    )


def vni_to_unicode(text: str) -> str:
    """Chuyển VNI-Windows → Unicode NFC VÔ ĐIỀU KIỆN (chỉ dùng khi biết chắc là VNI)."""
    return analyze_vni(unicodedata.normalize("NFC", text)).converted


def smart_to_unicode(text: str, prefer_vni: bool = False) -> str:
    """Tự nhận diện: chuyển nếu là VNI, giữ nguyên (NFC) nếu là Unicode/ASCII."""
    nfc_text = unicodedata.normalize("NFC", text)
    analysis = analyze_vni(nfc_text)
    return analysis.converted if _should_convert(analysis, prefer_vni) else nfc_text
