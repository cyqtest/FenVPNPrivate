@echo off
setlocal
cd /d "%~dp0"
echo [PerWindow] registering native messaging hosts (current user, no admin) ...
".\CoreService.exe" --register-hosts
if errorlevel 1 (
  echo [PerWindow] registration FAILED. Check the log: %LOCALAPPDATA%\PerWindow\logs
  pause
  exit /b 1
)
echo [PerWindow] registered entries:
reg query "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.perwindow.chrome" 2>nul
reg query "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.perwindow.edge" 2>nul
echo.
echo [PerWindow] starting core service ...
start "" "%~dp0CoreService.exe"
echo [PerWindow] done. Next: load the unpacked extensions
echo   chrome://extensions  -  select the extension\chrome folder
echo   edge://extensions    -  select the extension\edge  folder
pause
