@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || goto :failed
)
".venv\Scripts\python.exe" -c "import backend.server, cv2" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt || goto :failed
)
if /i "%~1"=="--check-gpu" (
  ".venv\Scripts\python.exe" -m backend.gpu_check
  if errorlevel 1 goto :failed
  exit /b 0
)
".venv\Scripts\python.exe" -c "import onnxruntime" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install onnxruntime==1.22.0 || goto :failed
)
if /i "%~1"=="--ai" (
  ".venv\Scripts\python.exe" -m backend.indoor --cuda || goto :failed
) else (
  ".venv\Scripts\python.exe" -m backend.indoor || goto :failed
)
".venv\Scripts\python.exe" -m backend.launch %*
if errorlevel 1 goto :failed
exit /b 0
:failed
echo Check Python 3.12 and the OpenGL driver. For CUDA issues try Start.cmd without AI.
pause
exit /b 1
