@echo off
setlocal
cd /d "%~dp0"
echo [PerWindow] registering native messaging hosts (current user, no admin) ...
".\CoreService.exe" --register-hosts
if errorlevel 1 (
  echo [PerWindow] registration FAILED. Check the log: perwindow-data\chrome\logs
  pause
  exit /b 1
)
echo.
echo [PerWindow] registered host names:
reg query "HKCU\Software\Google\Chrome\NativeMessagingHosts" 2>nul | findstr /i "perwindow"
reg query "HKCU\Software\Microsoft\Edge\NativeMessagingHosts" 2>nul | findstr /i "perwindow"
echo.
echo [PerWindow] done. Each service starts automatically when its extension connects.
echo   Load the matching extension for every browser you use:
echo     system Chrome  -^> extension\chrome
echo     ChromeGo       -^> extension\chrome-b
echo     Edge           -^> extension\edge
echo   Each browser imports its own subscription; data stays separate per browser.
echo   Need another browser? Add a row to instances.json, re-run this script,
echo   then load the generated extension\^<id^> folder in that browser.
pause
