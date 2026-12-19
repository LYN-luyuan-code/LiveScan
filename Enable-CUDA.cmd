@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || goto :failed
)
echo Optional CUDA 12.8 + cuDNN 9.8. Use a recent NVIDIA driver. Downloads several GB.
".venv\Scripts\python.exe" -m pip uninstall -y onnxruntime
".venv\Scripts\python.exe" -m pip install --only-binary=:all: --timeout 90 -r backend\requirements-gpu.txt || goto :failed
".venv\Scripts\python.exe" -m backend.indoor --cuda || goto :failed
echo CUDA depth test passed. Use Start-AI.cmd to enable.
pause
exit /b 0
:failed
echo Setup failed. Use Start.cmd for CPU inference.
pause
exit /b 1
