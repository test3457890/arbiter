@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m arbiter ui %*
    exit /b 0
)
set "PYTHONPATH=%~dp0src"
where pyw >nul 2>&1
if "%ERRORLEVEL%"=="0" (
    start "" pyw -3.12 -m arbiter ui %*
    exit /b 0
)
where pythonw >nul 2>&1
if "%ERRORLEVEL%"=="0" (
    start "" pythonw -m arbiter ui %*
    exit /b 0
)
python -m arbiter ui %*
exit /b %ERRORLEVEL%
