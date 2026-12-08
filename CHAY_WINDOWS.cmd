@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [LOI] Chua co moi truong .venv. Hay chay CAI_DAT_WINDOWS.cmd truoc.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if errorlevel 1 (
  echo [LOI] Moi truong .venv dang dung phien ban Python cu hon 3.11. Xoa thu muc .venv va chay lai CAI_DAT_WINDOWS.cmd.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" -c "import PySide6, certifi, selenium, cryptography" >nul 2>&1
if errorlevel 1 (
  echo [LOI] Thieu thu vien giao dien hoac thu vien he thong (PySide6 / certifi / selenium / cryptography).
  echo Hay chay lai CAI_DAT_WINDOWS.cmd de cai dat day du.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" desktop.py %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo Ung dung dong voi ma loi %EXIT_CODE%. Xem thong bao phia tren.
  pause
)
exit /b %EXIT_CODE%
