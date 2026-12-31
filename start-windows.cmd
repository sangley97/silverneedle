@echo off
rem SilverNeedle: start the local API and the web page on Windows (cmd, not PowerShell).
rem Double-click this file. The first run creates .venv, installs packages, SkillSpector, Gitleaks and OSV-Scanner;
rem later runs only start, and install again only when pyproject.toml or package-lock.json changed.
rem Both servers run in this window; closing the window stops both.
rem If SilverNeedle already runs, this only opens its page.
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

rem --- 1. Tools that must be on PATH ---------------------------------------------------------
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

rem --- 1b. Claude Code: only report. The app still starts without it (the scan works; the agent step needs it).
set "PYTHONIOENCODING=utf-8"
python scripts\launcher.py claude-check
set "PYTHONIOENCODING="

rem --- 2. Python environment. The marker records pyproject.toml, only after pip succeeded. ---
python scripts\launcher.py installed ".venv\.sn-installed" pyproject.toml && goto python_ready
if exist ".venv\.sn-installed" (
  echo Dang cai lai goi cho API vi ban nay can goi moi hoac chua ghi ma cua pyproject.toml. Neu SilverNeedle dang chay o cua so khac, hay dong cua so do truoc.
  rem Removed first: if this install is interrupted, the next run rebuilds .venv.
  del ".venv\.sn-installed"
) else (
  echo Dang tao moi truong Python va cai goi cho API ^(lan dau, mat vai phut^)...
  rem --clear: a folder left by an earlier interrupted run is rebuilt, not reused.
  python -m venv --clear .venv || goto end_fail
)
"%PY%" -m pip install -q -e ".[api]" || goto end_fail
python scripts\launcher.py mark ".venv\.sn-installed" pyproject.toml || goto end_fail
:python_ready

rem --- 3. Web packages. Same rule: the marker records package-lock.json, only after npm ci succeeded.
python scripts\launcher.py installed "apps\web\node_modules\.sn-installed" apps\web\package-lock.json && goto web_ready
echo Dang cai goi cho giao dien web. Neu SilverNeedle dang chay o cua so khac, hay dong cua so do truoc.
if exist "apps\web\node_modules\.sn-installed" del "apps\web\node_modules\.sn-installed"
call npm --prefix apps\web ci || goto end_fail
python scripts\launcher.py mark "apps\web\node_modules\.sn-installed" apps\web\package-lock.json || goto end_fail
:web_ready

rem --- 4. SkillSpector: use the given one, else install 2.14.0 into .skillspector ------------
call :skillspector

rem --- 4b. Gitleaks: use the given one, else download the pinned release into .gitleaks ------
call :gitleaks

rem --- 4c. OSV-Scanner: use the given one, else download 2.8.1 into .osv-scanner (checked by SHA-256)
call :osvscanner

rem --- 5. Ports: reuse a running SilverNeedle, skip ports used by other programs ---------------
echo Dang tim cong trong...
for /f "usebackq tokens=1,* delims==" %%A in (`"%PY%" scripts\launcher.py pick`) do set "%%A=%%B"
if not defined API_PORT goto end_fail
set "SILVERNEEDLE_PORT=%API_PORT%"

if "%API_RUNNING%"=="1" (
  echo API SilverNeedle da chay tai http://127.0.0.1:%API_PORT%, dung lai
  goto skip_api
)
echo Dang chay API tai http://127.0.0.1:%API_PORT%
start "" /b "%PY%" -m apps.api.main
:skip_api

if "%WEB_RUNNING%"=="1" (
  echo Giao dien SilverNeedle da chay tai http://127.0.0.1:%WEB_PORT%, dung lai
  goto skip_web
)
echo Dang chay giao dien tai http://127.0.0.1:%WEB_PORT%
start "" /b cmd /c "npm --prefix apps\web run dev -- --port %WEB_PORT% --strictPort"
:skip_web

rem --- 6. Open the page only after both answer as SilverNeedle -------------------------------
echo Dang doi hai dich vu san sang...
"%PY%" scripts\launcher.py wait %API_PORT% %WEB_PORT% 90 || (
  echo API hoac giao dien chua len sau 90 giay. Trinh duyet chua duoc mo. Xem thong bao phia tren.
  goto end_fail
)
start "" "http://127.0.0.1:%WEB_PORT%"
echo Dong cua so nay se tat cac dich vu do file nay bat (API va giao dien).
pause >nul
goto end_ok

rem --- subroutines -----------------------------------------------------------------------------
:skillspector
if defined SILVERNEEDLE_SKILLSPECTOR_BIN goto :eof
if exist ".skillspector\Scripts\skillspector.exe" if exist ".skillspector\.sn-installed" (
  set "SILVERNEEDLE_SKILLSPECTOR_BIN=%CD%\.skillspector\Scripts\skillspector.exe"
  goto :eof
)
echo Dang cai SkillSpector 2.14.0 vao .skillspector ^(chi lan dau^)...
python -m venv --clear .skillspector
if not exist ".skillspector\Scripts\python.exe" goto skillspector_failed
".skillspector\Scripts\python.exe" -m pip install -q skillspector==2.14.0
if errorlevel 1 goto skillspector_failed
type nul > ".skillspector\.sn-installed"
set "SILVERNEEDLE_SKILLSPECTOR_BIN=%CD%\.skillspector\Scripts\skillspector.exe"
goto :eof
:skillspector_failed
echo Canh bao: cai SkillSpector loi. Tiep tuc chay, nhung ket qua se bao "Chua du thong tin" cho den khi cai duoc.
echo Thu lai bang cach chay file nay lai, hoac dat SILVERNEEDLE_SKILLSPECTOR_BIN tro toi skillspector.exe.
goto :eof

:gitleaks
if defined SILVERNEEDLE_GITLEAKS_BIN goto :eof
if exist ".gitleaks\gitleaks.exe" if exist ".gitleaks\.sn-installed" goto gitleaks_ready
"%PY%" scripts\launcher.py get-gitleaks || goto :eof
:gitleaks_ready
set "SILVERNEEDLE_GITLEAKS_BIN=%CD%\.gitleaks\gitleaks.exe"
goto :eof

:osvscanner
if defined SILVERNEEDLE_OSV_BIN goto :eof
set "PYTHONIOENCODING=utf-8"
"%PY%" scripts\launcher.py osv .osv-scanner\osv-scanner.exe
if not errorlevel 1 set "SILVERNEEDLE_OSV_BIN=%CD%\.osv-scanner\osv-scanner.exe"
set "PYTHONIOENCODING="
goto :eof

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
