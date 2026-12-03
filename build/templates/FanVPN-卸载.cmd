@echo off
setlocal
cd /d "%~dp0"
echo [FanVPN Private] unregistering native messaging hosts ...
".\CoreService.exe" --unregister-hosts
echo [FanVPN Private] done. Finish the uninstall manually:
echo   1. remove the unpacked extensions (chrome://extensions, edge://extensions)
echo   2. delete this folder
echo   3. delete %LOCALAPPDATA%\FanVPNPrivate (database, logs, token)
pause
