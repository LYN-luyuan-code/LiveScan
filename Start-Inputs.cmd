@echo off
setlocal
cd /d "%~dp0"
if /i "%~1"=="--ai" (
  call Start.cmd --ai --port 8766
) else (
  call Start.cmd --port 8766
)
exit /b %errorlevel%
