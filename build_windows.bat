@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Once README.md adimlariyla .venv ortamini hazirlayin.
    exit /b 1
)
".venv\Scripts\python.exe" -m unittest discover -s tests -v
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --clean KecLoad.spec
if errorlevel 1 exit /b 1
copy /y README.md "dist\KecLoad\README.md" >nul
copy /y TEST_REPORT.md "dist\KecLoad\TEST_REPORT.md" >nul
copy /y requirements-lock.txt "dist\KecLoad\requirements-lock.txt" >nul
echo Hazir: %CD%\dist\KecLoad\KecLoad.exe
echo Dagitim icin dist\KecLoad klasorunun tamamini kopyalayin.
endlocal
