@echo off
rem Cai Graphify cho lap trinh vien HanaMedia (Windows).
rem Graphify la cong cu phat trien: KHONG thuoc ung dung, khong vao requirements*.txt hay bo cai.
rem   tools\graphify\setup.cmd
setlocal
if "%GRAPHIFY_VERSION%"=="" set "GRAPHIFY_VERSION=0.9.131"
cd /d "%~dp0\..\.."

where uv >nul 2>nul
if errorlevel 1 (
  echo Chua co uv. Cai bang:  winget install --id astral-sh.uv --exact --source winget --accept-package-agreements --accept-source-agreements
  echo roi mo cua so lenh moi va chay lai file nay.
  exit /b 1
)

echo ==^> Cai graphifyy==%GRAPHIFY_VERSION%
uv tool install --upgrade "graphifyy==%GRAPHIFY_VERSION%" || exit /b 1
set "GRAPHIFY=graphify"
where graphify >nul 2>nul
if errorlevel 1 (
  for /f "delims=" %%d in ('uv tool dir --bin') do set "GRAPHIFY=%%d\graphify.exe"
  uv tool update-shell >nul 2>nul
)

echo ==^> Dung Knowledge Graph (AST cuc bo, khong goi AI, khong can API key)
"%GRAPHIFY%" update . || exit /b 1

echo ==^> Cai git hook tu cap nhat do thi sau commit / checkout / merge
set "HAD_ATTRS=0"
git ls-files --error-unmatch .gitattributes >nul 2>nul && set "HAD_ATTRS=1"
"%GRAPHIFY%" hook install
if "%HAD_ATTRS%"=="0" if exist .gitattributes (
  findstr /v /c:"merge=graphify" .gitattributes >nul || del .gitattributes
)
git config --local --remove-section merge.graphify >nul 2>nul

echo.
echo Xong. Do thi nam o graphify-out\ (da gitignore). Thu:
echo   graphify query "luong tao video Veo"
echo   graphify def FlowVeo
endlocal
