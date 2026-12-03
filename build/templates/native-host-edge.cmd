@echo off
REM Portable wrapper: Edge native messaging host (lives in hosts\, exe one level up).
"%~dp0..\NativeHost.exe" --browser edge --service-url http://127.0.0.1:37651
