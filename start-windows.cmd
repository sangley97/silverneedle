@echo off
rem SilverNeedle: start the local API and the web page on Windows (cmd, not PowerShell).
rem Double-click this file. The first run creates .venv and installs packages; later runs only start.
rem Both servers run in this window. Closing the window stops both.
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem --- 1. Tools that must be on PATH -------------------------------------------------------
set "MISSING="
where python >nul 2>&1 || set "MISSING=%MISSING% python"
where node >nul 2>&1 || set "MISSING=%MISSING% node"
where npm >nul 2>&1 || set "MISSING=%MISSING% npm"
where git >nul 2>&1 || set "MISSING=%MISSING% git"
if defined MISSING goto missing_tools

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>&1
if errorlevel 1 (
  echo Thieu Python 3.12 tro len. Tai tai https://www.python.org/downloads/ , tick "Add python.exe to PATH", roi chay lai file nay.
  goto end_fail
)

rem --- 2. SkillSpector (scanner). Without it the app still runs, but labels stay "Chua du thong tin".
set "SKILLSPECTOR_MISSING="
if not defined SILVERNEEDLE_SKILLSPECTOR_BIN (
  where skillspector >nul 2>&1 || set "SKILLSPECTOR_MISSING=1"
)
if defined SKILLSPECTOR_MISSING (
  echo Canh bao: chua thay SkillSpector. Cai bang: python -m venv %USERPROFILE%\silverneedle-skillspector  roi  %USERPROFILE%\silverneedle-skillspector\Scripts\pip install skillspector==2.14.0
  echo Sau do dat bien moi truong SILVERNEEDLE_SKILLSPECTOR_BIN tro toi file skillspector.exe trong thu muc do.
  echo Tiep tuc chay, nhung ket qua se bao "Chua du thong tin" cho den khi cai xong.
)

rem --- 3. Python environment in .venv (inside the repo, ignored by git) ----------------------
if not exist ".venv\Scripts\python.exe" (
  echo Lan dau: tao moi truong Python va cai goi...
  python -m venv .venv || goto end_fail
  ".venv\Scripts\python.exe" -m pip install -q -e ".[api]" || goto end_fail
)

rem --- 4. Web packages -----------------------------------------------------------------------
if not exist "apps\web\node_modules" (
  echo Lan dau: cai goi cho giao dien web...
  call npm --prefix apps\web ci || goto end_fail
)

rem --- 5. Start both servers in this window; they stop when the window closes ----------------
echo Dang chay API tai http://127.0.0.1:8765 va giao dien tai http://127.0.0.1:5173
start "" /b ".venv\Scripts\python.exe" -m apps.api.main
start "" /b cmd /c "npm --prefix apps\web run dev"
timeout /t 4 /nobreak >nul
start "" "http://127.0.0.1:5173"
echo Dong cua so nay la tat ca hai (API va giao dien).
pause >nul
goto end_ok

:missing_tools
echo Thieu:%MISSING%
echo Cai dat nhu sau:
echo   python: https://www.python.org/downloads/ ^(3.12 tro len^)
echo   node va npm: https://nodejs.org/ ^(ban LTS^)
echo   git: https://git-scm.com/download/win
echo Cai xong, mo cua so moi roi chay lai file nay.
goto end_fail

:end_fail
echo.
echo Khong khoi dong duoc. Xem thong bao phia tren.
pause
exit /b 1

:end_ok
endlocal
exit /b 0
