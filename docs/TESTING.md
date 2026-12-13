# LiveScan 2.1.0 · 验证 / Verification

2026-12-13 · Windows x64 · Python 3.12 · GeForce RTX 2080 8 GiB · NVIDIA 610.88

本次使用隔离的合成输入、临时服务和随机回环端口。未使用真实扫描数据或回放，未验证手机相机、Android Keystore、实际测距误差或 Wi-Fi 性能。其他显卡只有精度选择逻辑的模拟测试。目标架构依据 [NVIDIA 现行清单](https://developer.nvidia.com/cuda-gpus)、[历史清单](https://developer.nvidia.com/cuda-legacy-gpus)及 [cuDNN 矩阵](https://docs.nvidia.com/deeplearning/cudnn/backend/v9.8.0/reference/support-matrix.html)。

The release tests used synthetic input and isolated processes. No captures, device replay or phone hardware were used. Camera alignment, Android Keystore, physical accuracy and Wi-Fi performance remain unverified. Only the RTX 2080 ran hardware tests. The other families have simulated precision-selection coverage.

## 复现 / Reproduction

先按 README 构建。以 PowerShell 在根目录运行，使用已安装的 Edge、.NET 8 SDK 和 NVIDIA 驱动。完整 APK 分发测试依赖已发布到本地 `builds/` 的安装包。只在测试实例运行。

Build as described in the README. Run in PowerShell with Edge, .NET 8 SDK and an NVIDIA driver. The distribution check requires the APK in `builds/`. Use test instances only.

```powershell
.\.venv\Scripts\python -m pip install -r backend/requirements-dev.txt
$python = '.\.venv\Scripts\python.exe'
.\Start.cmd --check-gpu
& $python -m pytest -q
& $python -m tests.quality release21
& $python -m tests.quality release21-ultra ultra
& $python -m tests.rescan --gpu
& $python -m tests.live
& $python -m tests.live --wide
& $python -m tests.live --full
& $python -m tests.live --full --preset ultra
& $python -m tests.dense
& $python -m tests.dense --preset ultra
& $python -m tests.preview
& $python -m tests.distribution --isolated
& $python -m tests.desktop_smoke
& $python -m tests.test_render_perf
& $python -m tests.benchmark 60 --live
& $python -m tests.benchmark 60 --live --preset ultra
$env:RGSCAN_NUMPY='1'
& $python -m pytest -q
& $python -m tests.quality release21-cpu ultra
Remove-Item Env:RGSCAN_NUMPY
```

以下是可选集成测试。CUDA 需先运行 `Enable-CUDA.cmd`。Kotlin 回环需要按 [tests/kotlin_loop.py](../tests/kotlin_loop.py) 在 `builds/android/toolchain/` 配置 JDK、Gradle 与依赖缓存，使用临时密钥。源码仓库和发布包均不含这些工具或模型权重。

Optional integration tests require CUDA setup via `Enable-CUDA.cmd` or a separate JDK, Gradle and dependency cache under `builds/android/toolchain/` as specified by [the Kotlin harness](../tests/kotlin_loop.py). The JVM harness uses temporary keys. Model weights and toolchains are excluded from distribution.

```powershell
& $python -m tests.kotlin_loop
& $python -m backend.depth --prepare-fp16
& $python -m tests.cuda_loop
& $python -m tests.cuda_loop --preset ultra
$env:RGSCAN_FP32='1'
& $python -m backend.depth
& $python -m tests.cuda_loop --preset high
Remove-Item Env:RGSCAN_FP32
```

## 结果 / Results

|检查 / Check|结果 / Result|
|---|---|
|OpenGL 4.3|48,537 points, 960×640 JPEG. GPU filter, cleaning, sorting and native fusion active.|
|合成墙面 / Synthetic wall|65 frames. Balanced and Ultra each covered 100% of the two target regions. P95 wall error 10.00 and 4.75 mm respectively.|
|大图 / Dense Ultra|3,800,000 initial points, 3,917,093 final, 400,000 preview. Verified 200 JPEGs.|
|实时 / Live|Balanced and Ultra at capacity retained 320,000 and 400,000 points. Wide test retained 225,527 points beyond 12 m with a 16 m radius.|
|客户端 / Clients|Edge preview, isolated QR, APK byte comparison, sign-in and reload passed. Two JVM loopback servers passed pairing, history and switching. WPF passed isolated start, preview, quality selection, restart and shutdown.|
|Android|Existing 2.0-debug, versionCode 11, ARM64. APK v2 signature and zip alignment verified.|
