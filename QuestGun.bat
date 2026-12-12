@echo off
rem Double-click to open the QuestGun settings window (no build needed).
cd /d "%~dp0"
py -3.11 -c "import numpy" 2>nul && (set "PY=py -3.11") || (set "PY=py")
%PY% -c "import numpy" 2>nul
if errorlevel 1 goto nodeps
%PY% questgun.py
if errorlevel 1 pause
exit /b
:nodeps
echo Python with the numpy package was not found.
echo   1. Install Python 3 from https://www.python.org/downloads/  (tick "Add python.exe to PATH")
echo   2. In a terminal run:   py -m pip install numpy
echo   3. Only for the SteamVR data source, also run:   py -m pip install openvr
pause
