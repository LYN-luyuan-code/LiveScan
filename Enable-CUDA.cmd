@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || goto :failed
)
echo Optional CUDA 12.8 + cuDNN 9.8. Use a recent NVIDIA driver. Downloads several GB.
".venv\Scripts\python.exe" -m pip install --only-binary=:all: --timeout 90 -r backend\requirements-gpu.txt || goto :failed
".venv\Scripts\python.exe" -m pip install --only-binary=:all: onnx==1.17.0 || echo Optional FP16 tools unavailable. Using original model.
".venv\Scripts\python.exe" -m backend.depth --prepare-fp16 || goto :failed
echo CUDA depth test passed. Use Start-AI.cmd to enable.
pause
exit /b 0
:failed
echo Setup failed. Start.cmd still supports ARCore depth.
pause
exit /b 1
