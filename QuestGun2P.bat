@echo off
rem Same as QuestGun.bat, but first checks that the virtual gamepad needed for player 2 is installed.
rem Two-player mode itself is a checkbox in the settings window.
cd /d "%~dp0"
py -3.11 -c "import numpy" 2>nul && (set "PY=py -3.11") || (set "PY=py")
%PY% -c "import numpy" 2>nul
if errorlevel 1 goto nodeps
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
exit /b
:nodeps
echo Python with the numpy package was not found. Run QuestGun.bat for instructions.
pause
