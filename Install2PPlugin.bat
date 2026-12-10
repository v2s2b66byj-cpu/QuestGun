@echo off
rem Copies the 2P development v1.1.0 QuestGun plugin into the game. Close the game before running this.
set "DEST=C:\Program Files (x86)\Steam\steamapps\common\THE HOUSE OF THE DEAD Remake\BepInEx\plugins"
cd /d "%~dp0"
if not exist "%DEST%\" goto nofolder
copy /y "plugin\v1.1.0-2P\QuestGunAbsoluteAim.dll" "%DEST%\QuestGunAbsoluteAim.dll"
if errorlevel 1 goto failed
echo.
echo OK: the game now uses the 2P development v1.1.0 plugin. To switch back, run Restore1PPlugin.bat.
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
