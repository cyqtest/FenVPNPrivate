@echo off
setlocal
cd /d "%~dp0"
echo [PerWindow] unregistering native messaging hosts ...
".\CoreService.exe" --unregister-hosts
echo [PerWindow] done. Finish the uninstall manually:
echo   1. remove the loaded extensions (chrome://extensions, edge://extensions)
echo   2. delete this folder (perwindow-data\ holds each instance's database)
pause
