@echo off
rem Create (or refresh) the Radio Desk desktop shortcut.
setlocal
pushd "%~dp0" || exit /b 1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make-shortcut.ps1"
if errorlevel 1 (echo. & echo Could not create the shortcut. & pause & exit /b 1)
popd
