@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   ĐÓNG GÓI PAYROLLSUITE v2.0 THÀNH ỨNG DỤNG WINDOWS (.exe)
echo ============================================================
echo.

set "PY_EXE="
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else (
    where python >nul 2>&1
    if not errorlevel 1 set "PY_EXE=python"
)

if "%PY_EXE%"=="" (
    echo [LỖI] Không tìm thấy Python. Vui lòng chạy install.bat trước.
    if "%~1"=="" pause
    exit /b 1
)

for /f "delims=" %%V in ('"%PY_EXE%" --version 2^>^&1') do echo [OK] Đang dùng %%V

reg query "HKCR\Excel.Application" >nul 2>&1
if errorlevel 1 (
    echo [CẢNH BÁO] Chưa phát hiện Microsoft Excel trên máy tính này.
) else (
    echo [OK] Phát hiện Microsoft Excel.
)

"%PY_EXE%" -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo [1/2] Đang cài đặt PyInstaller...
    "%PY_EXE%" -m pip install pyinstaller
    if errorlevel 1 (
        echo [LỖI] Không cài được PyInstaller.
        if "%~1"=="" pause
        exit /b 1
    )
) else (
    for /f "delims=" %%P in ('"%PY_EXE%" -m PyInstaller --version 2^>^&1') do echo [OK] PyInstaller %%P
)

echo [2/2] Đang đóng gói PayrollSuite.spec (chế độ onedir)...
"%PY_EXE%" -m PyInstaller --noconfirm --clean PayrollSuite.spec
if errorlevel 1 (
    echo.
    echo [LỖI] Đóng gói không thành công. Vui lòng xem thông báo lỗi ở trên.
    if "%~1"=="" pause
    exit /b 1
)

if not exist "dist\PayrollSuite\PayrollSuite.exe" (
    echo [LỖI] Không thấy tệp dist\PayrollSuite\PayrollSuite.exe sau khi đóng gói.
    if "%~1"=="" pause
    exit /b 1
)

where ie4uinit.exe >nul 2>&1
if not errorlevel 1 ie4uinit.exe -show >nul 2>&1

echo.
echo [HOÀN TẤT] Đã đóng gói thành công tại: dist\PayrollSuite\PayrollSuite.exe
echo            Khi chép sang máy khác, hãy chép NGUYÊN thư mục dist\PayrollSuite\ (gồm cả _internal).
exit /b 0
