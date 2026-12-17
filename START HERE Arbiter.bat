@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m arbiter ui %*
    exit /b %ERRORLEVEL%
)
set "PYTHONPATH=%~dp0src"
where py >nul 2>&1
if "%ERRORLEVEL%"=="0" (
    py -3.12 -m arbiter ui %*
    if not "%ERRORLEVEL%"=="0" py -m arbiter ui %*
    exit /b %ERRORLEVEL%
)
python -m arbiter ui %*
exit /b %ERRORLEVEL%
