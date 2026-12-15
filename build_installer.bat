@echo off
setlocal
cd /d "%~dp0"
call "%~dp0build_windows.bat"
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" scripts\build_installer.py
if errorlevel 1 exit /b 1
endlocal
