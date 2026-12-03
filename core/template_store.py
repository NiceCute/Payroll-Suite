"""Kho hồ sơ bố cục đã lưu (Tầng 1 của nhận diện 3 tầng) — JSON trong ``data/templates/``.

Hồ sơ được khóa bằng *dấu vân tay* dòng tiêu đề (``kind`` + các cặp ``cột=tiêu_đề_chuẩn_hóa``),
nên khi file tháng sau giữ nguyên cấu trúc, ánh xạ cột người dùng đã xác nhận được dùng lại ngay.
Ghi file theo kiểu nguyên tử (file tạm + ``os.replace``) để không bao giờ để lại JSON hỏng.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from core.i18n_catalog import tr
from core.logger import get_logger
from core.paths import DATA_DIR

_log = get_logger(__name__)

DEFAULT_PROFILE_PATH: Path = DATA_DIR / "templates" / "layout_profiles.json"
_FORMAT_VERSION = 1


class TemplateStoreError(Exception):
    """File hồ sơ bố cục hỏng hoặc hồ sơ không hợp lệ."""


@dataclass(slots=True)
class LayoutProfile:
    fingerprint: str
    kind: str  # "SOURCE" | "BANK"
    header_row: int
    column_map: dict[str, int]
    label: str = ""
    saved_at: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.fingerprint or self.kind not in ("SOURCE", "BANK"):
            raise TemplateStoreError(
                tr("template.err.invalid_profile", fingerprint=self.fingerprint, kind=self.kind),
            )
        min_col = 0 if self.kind == "SOURCE" else 1
        if self.header_row < 1 or any(
            isinstance(col, bool) or not isinstance(col, int) or col < min_col for col in self.column_map.values()
        ):
            raise TemplateStoreError(tr("template.err.invalid_index", fingerprint=self.fingerprint))
        if self.kind == "BANK" and "employee_id" in self.column_map:
            raise TemplateStoreError(tr("template.err.invalid_profile", fingerprint=self.fingerprint, kind=self.kind))
        by_col: dict[int, set[str]] = {}
        for fname, col in self.column_map.items():
            if col >= 1:
                by_col.setdefault(col, set()).add(fname)
        for group in by_col.values():
            if len(group) > 1 and not (self.kind == "SOURCE" and group <= {"employee_id", "bank_account"}):
                raise TemplateStoreError(tr("template.err.duplicate_col", fingerprint=self.fingerprint))


class TemplateStore:
    """Đọc/ghi hồ sơ bố cục. Mỗi thao tác đọc lại file → an toàn khi nhiều cửa sổ cùng dùng."""

    def __init__(self, path: Path = DEFAULT_PROFILE_PATH) -> None:
        self.path = Path(path)

    def _load(self) -> dict[str, LayoutProfile]:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            items = payload.get("profiles", [])
            profiles = [LayoutProfile(**item) for item in items]
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise TemplateStoreError(f"File hồ sơ bố cục bị hỏng: {self.path} ({exc})") from exc
        return {self._key(p.kind, p.fingerprint): p for p in profiles}

    @staticmethod
    def _key(kind: str, fingerprint: str) -> str:
        return f"{kind}:{fingerprint}"

    def _dump(self, profiles: dict[str, LayoutProfile]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": _FORMAT_VERSION, "profiles": [asdict(p) for p in profiles.values()]}
        fd, tmp_name = tempfile.mkstemp(prefix=".profiles_", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    def get(self, kind: str, fingerprint: str) -> LayoutProfile | None:
        return self._load().get(self._key(kind, fingerprint))

    def list_profiles(self) -> list[LayoutProfile]:
        return list(self._load().values())

    def save(self, profile: LayoutProfile) -> LayoutProfile:
        profile.validate()
        profile.saved_at = profile.saved_at or datetime.now().isoformat(timespec="seconds")
        profiles = self._load()
        profiles[self._key(profile.kind, profile.fingerprint)] = profile
        self._dump(profiles)
        _log.info("Lưu hồ sơ bố cục %s/%s (%s): %s", profile.kind, profile.fingerprint, profile.label,
                  profile.column_map)
        return profile

    def delete(self, kind: str, fingerprint: str) -> bool:
        profiles = self._load()
        removed = profiles.pop(self._key(kind, fingerprint), None)
        if removed is not None:
            self._dump(profiles)
        return removed is not None
