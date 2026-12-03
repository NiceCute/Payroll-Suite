@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY_EXE="
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import PySide6, openpyxl, xlrd, win32com" >nul 2>&1
        if not errorlevel 1 set "PY_EXE=python"
    )
)

if "%PY_EXE%"=="" (
    echo [LỖI] Chưa cài đặt môi trường chạy cho PayrollSuite.
    echo       Vui lòng nháy đúp file install.bat trước, sau đó mở lại run.bat.
    if "%~1"=="" pause
    exit /b 1
)

reg query "HKCR\Excel.Application" >nul 2>&1
if errorlevel 1 (
    echo [CẢNH BÁO] Chưa phát hiện Microsoft Excel. Chức năng xuất và cập nhật tệp Excel có thể không chạy.
)

"%PY_EXE%" "%~dp0app.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [LỖI] PayrollSuite dừng với mã lỗi %EXIT_CODE%. Vui lòng xem nhật ký trong thư mục data\logs\.
    if "%~1"=="" pause
)
exit /b %EXIT_CODE%
