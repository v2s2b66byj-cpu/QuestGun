@echo off
rem Double-click to open the QuestGun settings window (no build needed).
cd /d "%~dp0"
py -3.11 -c "import openvr, numpy" 2>nul && (set "PY=py -3.11") || (set "PY=py")
%PY% questgun.py
if errorlevel 1 pause
