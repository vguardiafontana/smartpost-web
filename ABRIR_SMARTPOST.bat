@echo off
cd /d "%~dp0"
if exist "runtime-portable\pythonw.exe" (
    start "" "runtime-portable\pythonw.exe" "desktop.py"
) else (
    start "" wscript.exe "%~dp0ABRIR_SMARTPOST.vbs"
)
exit /b
