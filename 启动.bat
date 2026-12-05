@echo off
chcp 65001 >nul
cd /d "%~dp0"
for %%f in (手机投屏_v*.exe) do (
    start "" "%%f"
    exit /b
)
if exist "手机投屏.exe" (
    start "" "手机投屏.exe"
    exit /b
)
start "" pythonw app\main.py
