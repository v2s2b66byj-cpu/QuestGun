@echo off
rem Copies the single-player (v1.0.1) QuestGun plugin into THE HOUSE OF THE DEAD Remake. Close the game before running this.
rem The game folder is looked up in Steam's library list. If it is not found, drag the game folder onto this file,
rem or run:   Restore1PPlugin.bat "D:\SteamLibrary\steamapps\common\THE HOUSE OF THE DEAD Remake"
cd /d "%~dp0"
py -3.11 -c "import numpy" 2>nul && (set "PY=py -3.11") || (set "PY=py")
if "%~1"=="" goto auto
%PY% questgun.py --install-plugin v1.0.1-1P --game-dir "%~1"
goto end
:auto
%PY% questgun.py --install-plugin v1.0.1-1P
:end
echo.
echo To switch to the other version, run Install2PPlugin.bat.
pause
