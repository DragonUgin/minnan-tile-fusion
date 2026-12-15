@echo off
cd /d "%~dp0"
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
set "HZ_HOST=127.0.0.1"
set "HZ_PORT=8765"
set "HZ_DATA=%~dp0data"
echo Starting hz-clean on http://127.0.0.1:8765
"%PY%" "service\server.py"
if errorlevel 1 pause
