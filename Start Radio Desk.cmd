@echo off
setlocal
pushd "%~dp0electron" || exit /b 1
where npm.cmd >nul 2>nul || (echo Install Node.js from https://nodejs.org/ before running Radio Desk. & pause & exit /b 1)
if not exist "node_modules\electron\dist\electron.exe" (
    call npm ci
    if errorlevel 1 (pause & exit /b 1)
)
call npm start -- --demo
if errorlevel 1 pause
popd
