@echo off
rem Copies the stable 1P v1.0.1 QuestGun plugin into the game. Close the game before running this.
set "DEST=C:\Program Files (x86)\Steam\steamapps\common\THE HOUSE OF THE DEAD Remake\BepInEx\plugins"
cd /d "%~dp0"
if not exist "%DEST%\" goto nofolder
copy /y "plugin\v1.0.1-1P\QuestGunAbsoluteAim.dll" "%DEST%\QuestGunAbsoluteAim.dll"
if errorlevel 1 goto failed
echo.
echo OK: the game now uses the stable 1P v1.0.1 plugin. To switch back, run Install2PPlugin.bat.
pause
exit /b 0
:nofolder
echo Game plugin folder not found:
echo   "%DEST%"
pause
exit /b 1
:failed
echo.
echo FAILED. Close the game first, then run this again.
pause
exit /b 1
