@echo off
rem Build LayerHUD.exe into dist\
cd /d "%~dp0"
.venv\Scripts\python.exe -m PyInstaller --clean -y LayerHUD.spec
if errorlevel 1 (
  echo BUILD FAILED
  exit /b 1
)
echo.
echo Done: dist\LayerHUD.exe
