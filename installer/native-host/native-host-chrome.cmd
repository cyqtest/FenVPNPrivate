@echo off
REM Dev wrapper: Chrome native messaging host (per-machine paths; the
REM installer regenerates this file with install-dir paths at build time).
cd /d F:\CYQ\ProgramPy\FanVPNPrivate
"F:\CYQ\ProgramPy\FanVPNPrivate\venv\Scripts\pythonw.exe" -m agent.native_host --browser chrome --service-url http://127.0.0.1:37651
