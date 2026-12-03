@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   CÀI ĐẶT MÔI TRƯỜNG CHẠY PAYROLLSUITE v2.0
echo ============================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [LỖI] Không tìm thấy Python trên máy tính này.
    echo       Vui lòng cài Python 3.12+ bản 64-bit tại https://www.python.org/downloads/
    echo       (nhớ tích chọn "Add python.exe to PATH" khi cài đặt).
    echo.
    if "%~1"=="" pause
    exit /b 1
)

for /f "delims=" %%V in ('python --version 2^>^&1') do set "PY_VER=%%V"
echo [OK] Phát hiện %PY_VER%

reg query "HKCR\Excel.Application" >nul 2>&1
if errorlevel 1 (
    echo [CẢNH BÁO] Chưa phát hiện Microsoft Excel trên máy tính này.
    echo            PayrollSuite cần Microsoft Excel để xuất và kiểm tra tệp .xls/.xlsx.
    echo.
) else (
    echo [OK] Phát hiện Microsoft Excel.
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Đang tạo môi trường ảo .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [LỖI] Không tạo được thư mục .venv.
        if "%~1"=="" pause
        exit /b 1
    )
) else (
    echo [1/2] Đã có sẵn thư mục .venv.
)

echo [2/2] Đang cài đặt các thư viện trong requirements.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [LỖI] Cài đặt thư viện không thành công. Vui lòng kiểm tra kết nối mạng.
    if "%~1"=="" pause
    exit /b 1
)

echo.
echo [HOÀN TẤT] Đã cài đặt xong! Nháy đúp file run.bat để mở PayrollSuite.
exit /b 0
