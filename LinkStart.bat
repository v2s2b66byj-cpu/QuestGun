@echo off
setlocal EnableExtensions
rem With the headset connected over USB: start QuestGun Link on it, print its Wi-Fi address, and show the app's log.
rem The log is what to copy when something does not work.

set "SDK="
if defined ANDROID_HOME if exist "%ANDROID_HOME%\platform-tools\adb.exe" set "SDK=%ANDROID_HOME%"
if not defined SDK if defined ANDROID_SDK_ROOT if exist "%ANDROID_SDK_ROOT%\platform-tools\adb.exe" set "SDK=%ANDROID_SDK_ROOT%"
if not defined SDK if exist "%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe" set "SDK=%LOCALAPPDATA%\Android\Sdk"
if not defined SDK goto noadb
set "ADB=%SDK%\platform-tools\adb.exe"

"%ADB%" start-server >nul 2>nul
"%ADB%" get-state >nul 2>nul
if errorlevel 1 goto nodevice

"%ADB%" logcat -c
"%ADB%" shell am start -n com.questgun.link/android.app.NativeActivity
echo.
echo [Link] Headset Wi-Fi address (type it into the QuestGun settings window if automatic search fails):
"%ADB%" shell ip -f inet addr show wlan0
echo.
echo [Link] Log from the headset app. Press Ctrl+C to stop watching; the app keeps running.
"%ADB%" logcat -s QuestGunLink
goto done

:noadb
echo [Link] adb was not found. Install Android Studio, or start QuestGun Link inside the headset:
echo [Link] Library - filter "Unknown Sources" - QuestGun Link.
goto done
:nodevice
echo [Link] No headset is connected over USB, or USB debugging has not been allowed inside the headset.
echo [Link] You can also start the app inside the headset: Library - filter "Unknown Sources" - QuestGun Link.
:done
echo.
pause
