@echo off
setlocal
cd /d "%~dp0"
if exist "dist\KecLoad\KecLoad.exe" (
    start "" "%~dp0dist\KecLoad\KecLoad.exe"
    exit /b 0
)
if exist ".venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
    exit /b 0
)
echo README.md adimlariyla Python ortamini kurun.
pause
endlocal
