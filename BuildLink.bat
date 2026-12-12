@echo off
setlocal EnableExtensions
rem Build QuestGun Link (the small app that runs inside the headset) and optionally install it over USB.
rem Needs Android Studio installed once: it brings the JDK, the Android SDK and adb.
rem The first build downloads Gradle, the Android Gradle plugin, the NDK and CMake (about 2-3 GB, 10-20 minutes).

cd /d "%~dp0link"
if errorlevel 1 goto nofolder

rem --- JDK: prefer the one bundled with Android Studio, else JAVA_HOME ---
set "JDK="
if exist "%ProgramFiles%\Android\Android Studio\jbr\bin\java.exe" set "JDK=%ProgramFiles%\Android\Android Studio\jbr"
if not defined JDK if defined JAVA_HOME if exist "%JAVA_HOME%\bin\java.exe" set "JDK=%JAVA_HOME%"
if not defined JDK goto nojdk
set "JAVA_HOME=%JDK%"

rem --- Android SDK: ANDROID_HOME, ANDROID_SDK_ROOT, or Android Studio's default location ---
set "SDK="
if defined ANDROID_HOME if exist "%ANDROID_HOME%\platform-tools" set "SDK=%ANDROID_HOME%"
if not defined SDK if defined ANDROID_SDK_ROOT if exist "%ANDROID_SDK_ROOT%\platform-tools" set "SDK=%ANDROID_SDK_ROOT%"
if not defined SDK if exist "%LOCALAPPDATA%\Android\Sdk\platform-tools" set "SDK=%LOCALAPPDATA%\Android\Sdk"
if not defined SDK goto nosdk
set "ANDROID_HOME=%SDK%"
set "ANDROID_SDK_ROOT="

echo [Link] JDK:         %JAVA_HOME%
echo [Link] Android SDK: %ANDROID_HOME%
echo [Link] Building. The first run downloads about 2-3 GB and can take 10-20 minutes.
echo.
call gradlew.bat --console=plain assembleDebug
if errorlevel 1 goto buildfailed
if not exist "app\build\outputs\apk\debug\app-debug.apk" goto buildfailed
copy /y "app\build\outputs\apk\debug\app-debug.apk" "%~dp0QuestGunLink.apk" >nul
echo.
echo [Link] Built: %~dp0QuestGunLink.apk

set "ADB=%ANDROID_HOME%\platform-tools\adb.exe"
if not exist "%ADB%" goto noadb
"%ADB%" start-server >nul 2>nul
"%ADB%" get-state >nul 2>nul
if errorlevel 1 goto nodevice
echo.
choice /c YN /n /m "[Link] A headset is connected over USB. Install the APK on it now? [Y/N] "
if errorlevel 2 goto done
"%ADB%" install -r "%~dp0QuestGunLink.apk"
if errorlevel 1 goto installfailed
echo.
choice /c YN /n /m "[Link] Installed. Start QuestGun Link on the headset now? [Y/N] "
if errorlevel 2 goto done
"%ADB%" shell am start -n com.questgun.link/android.app.NativeActivity
echo [Link] Started. The headset shows a black screen while it runs; that is expected.
echo [Link] In the QuestGun settings window choose the data source "QuestGun Link", then press Start.
goto done

:nofolder
echo [Link] The "link" folder is missing next to this file.
goto done
:nojdk
echo [Link] No JDK found. Install Android Studio from https://developer.android.com/studio
echo [Link] Open it once and finish the setup wizard so it downloads the Android SDK, then run this again.
goto done
:nosdk
echo [Link] The Android SDK was not found. Open Android Studio once and finish the setup wizard
echo [Link] (it installs the SDK into %LOCALAPPDATA%\Android\Sdk), then run this again.
goto done
:buildfailed
echo.
echo [Link] The build failed. If the messages above mention a licence, the NDK or CMake:
echo [Link]   Android Studio - More Actions - SDK Manager - SDK Tools - tick "NDK (Side by side)" and "CMake" - Apply
echo [Link] then run this again. Otherwise copy the last 30 lines above and send them along.
goto done
:noadb
echo [Link] adb was not found in the SDK, so the APK was not installed.
echo [Link] Install it yourself with SideQuest or Meta Quest Developer Hub.
goto done
:nodevice
echo.
echo [Link] No headset is connected over USB (or USB debugging has not been allowed), so nothing was installed.
echo [Link] To install: turn on developer mode for the headset in the Meta Horizon phone app, plug the headset
echo [Link] into this PC, put it on and accept "Allow USB debugging", then run this again.
echo [Link] Or install QuestGunLink.apk yourself with SideQuest or Meta Quest Developer Hub.
goto done
:installfailed
echo [Link] adb could not install the APK. See the message above.
:done
echo.
pause
