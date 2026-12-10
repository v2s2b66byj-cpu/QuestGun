@echo off
rem Double-click to build QuestGun.exe from questgun.py (needs internet the first time).
setlocal
cd /d "%~dp0"
py -3.11 -c "import sys" 2>nul && (set "PY=py -3.11") || (set "PY=py")
echo [1/2] Installing build tools...
%PY% -m pip install --upgrade pyinstaller openvr numpy
if errorlevel 1 goto fail
echo.
echo [2/2] Building QuestGun.exe - this takes a minute or two...
%PY% -m PyInstaller --noconfirm --clean --onefile --console --name QuestGun --collect-all openvr questgun.py
if errorlevel 1 goto fail
copy /y "dist\QuestGun.exe" "QuestGun.exe" >nul
if errorlevel 1 goto fail
echo.
echo Done. QuestGun.exe is now in this folder. Double-click it to start.
pause
exit /b 0
:fail
echo.
echo Build failed. Copy the messages above and send them to Claude.
pause
exit /b 1
