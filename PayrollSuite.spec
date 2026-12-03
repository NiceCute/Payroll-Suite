# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec đóng gói PayrollSuite v2.0 (chế độ onedir, không hiện cửa sổ dòng lệnh).

- Tài nguyên chỉ đọc (i18n/, templates/, gui/assets/) đóng gói vào _internal (sys._MEIPASS).
- Toàn bộ dữ liệu làm việc của kế toán (data/master.db, settings.json, vn_holidays_user.json,
  backup/, output/, logs/) nằm BÊN NGOÀI _internal (cùng cấp với PayrollSuite.exe).
"""

from pathlib import Path

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "i18n" / "vi.json"), "i18n"),
    (str(ROOT / "i18n" / "en.json"), "i18n"),
    (str(ROOT / "templates" / "vn_holidays.json"), "templates"),
    (str(ROOT / "gui" / "assets" / "check.svg"), "gui/assets"),
    (str(ROOT / "gui" / "assets" / "chevron_down.svg"), "gui/assets"),
    (str(ROOT / "gui" / "assets" / "chevron_up.svg"), "gui/assets"),
    (str(ROOT / "gui" / "assets" / "app_icon.ico"), "gui/assets"),
    (str(ROOT / "gui" / "assets" / "app_icon.png"), "gui/assets"),
    (str(ROOT / "gui" / "assets" / "app_icon.svg"), "gui/assets"),
]

hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
    "pythoncom",
    "pywintypes",
    "win32api",
    "win32com",
    "win32com.client",
    "win32con",
    "win32event",
    "win32process",
    "openpyxl",
    "openpyxl.cell._writer",
    "xlrd",
    "sqlite3",
]

excludes = [
    "pytest",
    "_pytest",
    "scipy",
    "numpy",
    "matplotlib",
    "pandas",
    "tkinter",
    "PIL",
    "formulas",
    "fpdf",
    "pyexcel",
    "pyexcel_io",
    "pyexcel_xls",
    "pyexcel_xlsx",
    "pyxlsb",
    "xlwt",
    "Pygments",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.QtMultimedia",
]

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PayrollSuite",
    icon=str(ROOT / "gui" / "assets" / "app_icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PayrollSuite",
)
