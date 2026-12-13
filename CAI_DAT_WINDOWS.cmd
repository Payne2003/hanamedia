@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>&1
if errorlevel 1 (
  set "HANA_PYTHON=python"
) else (
  set "HANA_PYTHON=py -3"
)

%HANA_PYTHON% -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if errorlevel 1 (
  echo [LOI] Can cai Python 3.11 tro len tu https://www.python.org/downloads/windows/
  echo Khi cai dat, hay tick chon "Add Python to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Dang tao moi truong ao .venv...
  %HANA_PYTHON% -m venv .venv
  if errorlevel 1 goto failed
)

echo Dang cai dat thu vien can thiet (bao gom PySide6, Selenium, Playwright, certifi)...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

echo Dang kiem tra cac thu vien quan trong...
".venv\Scripts\python.exe" -c "import PySide6, selenium, playwright, cryptography, certifi, imageio_ffmpeg, openpyxl, yt_dlp"
if errorlevel 1 (
  echo [LOI] Mot so thu vien chua nap duoc sau khi cai dat.
  goto failed
)

echo.
echo Cai dat hoan tat. Mo CHAY_WINDOWS.cmd de khoi chay giao dien Desktop.
pause
exit /b 0

:failed
echo.
echo [LOI] Cai dat chua thanh cong. Kiem tra ket noi Internet va Python 3.11+ roi chay lai.
pause
exit /b 1
