@echo off
setlocal
cd /d "%~dp0"
echo [PerWindow] unregistering native messaging hosts ...
".\CoreService.exe" --unregister-hosts
echo [PerWindow] done. Finish the uninstall manually:
echo   1. remove the unpacked extensions (chrome://extensions, edge://extensions)
echo   2. delete this folder
echo   3. delete %LOCALAPPDATA%\PerWindow (database, logs, token)
pause
