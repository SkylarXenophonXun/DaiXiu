@echo off
chcp 65001 >nul
echo [1/3] Installing dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

echo [2/3] Generating icon.ico...
python make_icon.py
if errorlevel 1 exit /b 1

echo [3/3] Packaging DaiXiu.exe...
python -m PyInstaller --noconfirm --clean --noconsole --onefile --name DaiXiu --icon icon.ico --add-data "daixiu.html;." --collect-all webview --collect-all pythonnet --collect-all clr_loader app.py
if errorlevel 1 exit /b 1

echo.
echo Build succeeded: dist\DaiXiu.exe
pause
