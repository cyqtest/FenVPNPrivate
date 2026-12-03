@echo off
setlocal
cd /d "%~dp0"
echo [FanVPN Private] registering native messaging hosts (current user, no admin) ...
".\CoreService.exe" --register-hosts
if errorlevel 1 (
  echo [FanVPN Private] registration FAILED. Check the log: %LOCALAPPDATA%\FanVPNPrivate\logs
  pause
  exit /b 1
)
echo [FanVPN Private] registered entries:
reg query "HKCU\Software\Google\Chrome\NativeMessagingHosts\com.fanvpnprivate.chrome" 2>nul
reg query "HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.fanvpnprivate.edge" 2>nul
echo.
echo [FanVPN Private] starting core service ...
start "" "%~dp0CoreService.exe"
echo [FanVPN Private] done. Next: load the unpacked extensions
echo   chrome://extensions  -  select the extension\chrome folder
echo   edge://extensions    -  select the extension\edge  folder
pause
