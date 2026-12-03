"""Đường dẫn chuẩn của ứng dụng (không phụ thuộc GUI).

- ``APP_ROOT``: thư mục chứa file ``.exe`` (khi đóng gói PyInstaller, ``sys.frozen``) hoặc gốc mã nguồn.
  Dữ liệu ghi của người dùng (``DATA_DIR``: ``master.db``, ``settings.json``, ``backup/``, ``logs/``)
  LUÔN nằm ngoài ``APP_ROOT`` để tồn tại bền vững giữa các lần chạy.
- ``BUNDLE_ROOT``: ``sys._MEIPASS`` khi chạy bản đóng gói ``.exe``, ngược lại bằng ``APP_ROOT``.
  Tài nguyên tĩnh chỉ đọc (``i18n/``, ``templates/vn_holidays.json``, ``gui/assets/``) nằm trong ``BUNDLE_ROOT``.
"""

from __future__ import annotations

import sys
from pathlib import Path


def app_root() -> Path:
    """Trả về thư mục gốc ứng dụng (chứa ``.exe`` khi đóng gói hoặc thư mục gốc dự án)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def bundle_root() -> Path:
    """Trả về thư mục chứa tài nguyên tĩnh đóng gói kèm (``sys._MEIPASS`` khi chạy ``.exe``)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass).resolve()
    return app_root()


APP_ROOT: Path = app_root()
BUNDLE_ROOT: Path = bundle_root()

# Tài nguyên tĩnh đóng gói kèm (.exe → sys._MEIPASS)
I18N_DIR: Path = BUNDLE_ROOT / "i18n"
DEFAULT_HOLIDAYS_PATH: Path = BUNDLE_ROOT / "templates" / "vn_holidays.json"
ASSETS_DIR: Path = BUNDLE_ROOT / "gui" / "assets"

# Dữ liệu làm việc của người dùng (luôn nằm cạnh .exe / gốc dự án)
DATA_DIR: Path = APP_ROOT / "data"
LOG_DIR: Path = DATA_DIR / "logs"
BACKUP_DIR: Path = DATA_DIR / "backup"
SETTINGS_PATH: Path = DATA_DIR / "settings.json"
MASTER_DB_PATH: Path = DATA_DIR / "master.db"
