@echo off
rem Double-click to open the QuestGun settings window - 2P development build.
rem This folder has its own settings and calibration files; the stable 1P version one folder up is not touched.
cd /d "%~dp0"
py -3.11 -c "import openvr, numpy" 2>nul && (set "PY=py -3.11") || (set "PY=py")
%PY% -c "import vgamepad" 2>nul
if errorlevel 1 goto nopad
goto run
:nopad
echo [2P] The virtual gamepad is not ready: vgamepad is not installed, or the ViGEmBus driver is missing.
echo [2P] To install, run this once in a terminal:   %PY% -m pip install vgamepad
echo [2P] Without it player 2's crosshair still moves, but player 2's buttons do nothing.
echo.
:run
%PY% questgun.py
if errorlevel 1 pause
