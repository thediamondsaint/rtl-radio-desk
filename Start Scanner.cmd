@echo off
cd /d "%~dp0"
where pythonw.exe >nul 2>&1
if errorlevel 1 (
    python.exe "%~dp0scanner.py"
    if errorlevel 1 pause
) else (
    start "" pythonw.exe "%~dp0scanner.py"
)
