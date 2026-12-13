@echo off
setlocal
cd /d "%~dp0"
if not exist "builds\desktop\2.0\LiveScan.exe" (
  dotnet publish frontend/desktop/LiveScan.csproj -c Release --artifacts-path builds/desktop-artifacts -o builds/desktop/2.0 --nologo -p:DebugType=None -p:DebugSymbols=false
  if errorlevel 1 (
    echo Install the .NET 8 SDK or use the prebuilt Windows desktop package.
    pause
    exit /b 1
  )
)
start "" /D "%~dp0." "%~dp0builds\desktop\2.0\LiveScan.exe"
