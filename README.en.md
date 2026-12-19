# LiveScan

[简体中文](README.md) · **English** · [Download v3.3.0](https://github.com/LYN-luyuan-code/LiveScan/releases/tag/v3.3.0) · [Build from source](#build-from-source) · [Tests](docs/TESTING.md)

LiveScan 3.3 (compatible with Android 3.1) uses an ordinary rear camera. The PC estimates depth and motion from JPEGs, timestamps and camera intrinsics. An optional gravity reference levels the first valid frame. No ARCore installation is needed. Distances, scale and exported positions are estimates.

![Synthetic balls, floor and wall in the follow view](docs/preview.jpg)

*The project renderer produced this view from synthetic RGB-D frames. The arrow and grid are preview overlays.*

## Deploy and make your first scan

1. **PC** — Use Windows x64, a recent NVIDIA driver and [64-bit Python 3.12](https://www.python.org/downloads/windows/) with the Windows `py` launcher. The optional desktop console requires the [.NET 8 Desktop Runtime x64](https://dotnet.microsoft.com/download/dotnet/8.0). The browser UI works without .NET.
2. **Bundle** — Download **LiveScan-Desktop.zip** from [v3.3.0](https://github.com/LYN-luyuan-code/LiveScan/releases/tag/v3.3.0), verify it against **SHA256SUMS.txt**, and extract the entire archive into a writable directory. The bundle includes the Windows console, native DLL, web UI and Android 3.1-debug APK. You can also [build from source](#build-from-source). Use RGS3-compatible versions on both devices.
3. **Start** — Double-click **Start.cmd**. Initial Python setup needs internet access. Keep the terminal open. Open the [local workbench](http://127.0.0.1:8765/) if it does not open automatically. Try **查看模拟场景** (synthetic demo) on an empty server. For a standalone synthetic test, run `.\Start.cmd --check-gpu` in PowerShell. This opens no sockets and never touches a running map. After initial setup, **Start-Desktop.cmd** opens the desktop console for local service control, preview and export.
4. **Phone** — Use Android 8.0+ with camera permission. On the same trusted LAN, scan the QR code under **连接手机** to install the 3.1 debug build. Use **补光** for the torch in dim light.
5. **Pair** — In 实时高斯, enter the PC's LAN IPv4 address, port (default 8765) and pairing code in separate fields. Press **连接** (connect). Wait for both upload and preview channels to come online, then tap **开始** (start). Move slowly sideways across a well-lit, textured surface. Watch the tracking indicator and point count. Move back to a known view after tracking loss.
6. **Save** — **暂停** pauses capture and **开始** resumes it. **停止** stops upload and retains the map in memory. Choose **全图** (whole map) before **导出模型 .ply** or **导出 PLY** to save all retained points. **重置** (reset), enabling live mode and shutting down the server discard unsaved data. Use Ctrl+C or run `Stop.cmd` and type `STOP` when finished.

> Use only on a trusted LAN. HTTP and WebSocket carry images and credentials in clear text. Restrict inbound TCP 8765 to your trusted private subnet. Do not forward it to the internet. Before upgrading, export the map, disconnect the phone and stop the old server. A fresh installation generates a new pairing code.

## GeForce compatibility

Normal startup uses OpenGL 4.3 compute shaders. OpenGL 3.3 supports GPU drawing with some CPU fallback. Scanning works without a CUDA Toolkit installation. Only the RTX 2080 was tested on physical hardware for this release.

|Target family|Optional AI precision|Evidence|
|---|---|---|
|GTX 1080 and 1080 Ti (Pascal)|FP32|Simulated selection tests|
|GTX 16 and RTX 20 (Turing)|Prefer FP16|Hardware test on RTX 2080 only|
|RTX 30, 40 and 50 (Ampere, Ada and Blackwell)|Prefer FP16|Simulated selection tests|

Check the renderer name and `gpu_filter`, `gpu_clean` and `gpu_order` in `--check-gpu`. If a laptop selects integrated graphics, set Python to High performance under Windows display graphics settings and check again. On multi-GPU systems, CUDA uses logical device 0 after `CUDA_VISIBLE_DEVICES` is applied. Windows selects OpenGL independently.

### Optional CUDA acceleration

Stop the service before changing dependencies. Run **Enable-CUDA.cmd** to install the CUDA 12.8 runtime libraries, cuDNN 9.8 and ONNX Runtime GPU. Allow several GB for packages and model files. Use a current driver for your card, at least 570.65 on Windows. See [NVIDIA's matrix](https://docs.nvidia.com/deeplearning/cudnn/backend/v9.8.0/reference/support-matrix.html) and [ONNX Runtime CUDA requirements](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html).

Setup verifies the downloaded model and runs inference. After a successful test, use **Start-AI.cmd**. Unknown capability or missing verified FP16 weights selects FP32. If FP16 initialization or the first inference fails, startup retries CUDA FP32. Set `$env:RGSCAN_FP32='1'` in PowerShell before launching to force FP32. If CUDA setup fails, use **Start.cmd**. Frames with inference errors are excluded from fusion.

Select an available rear camera or zoom setting using the phone’s 焦段 control. Pause and drain uploads before changing it. Point back to an overlapping scanned area and resume. New maps use a valid gravity reference when available. Fine quality presets increase neural depth inference resolution.

## How reconstruction works

On supported CUDA GPUs, version 3.3 uses Metric3D V2 Small and the JPEG focal lengths to estimate camera-scale depth. Setup downloads and verifies its optional 76 MB model. CPU or a missing model uses Depth Anything V2. Select `$env:RGSCAN_DEPTH_MODEL='depth-anything'` before startup to use the earlier model. The selected model is fixed during reconstruction.

Verified visual revisits can correct recent submaps and merge coincident voxels. Larger relocalizations correct the active pose while older reconstructed geometry can retain drift. The read-only panel reports successful corrections and merged voxel rows. [Metric3D](https://github.com/YvanYin/Metric3D) · [LoopSplat](https://arxiv.org/abs/2408.10154)


Version 3.2 adds CUDA XFeat learned local features, bounded multi-keyframe pose refinement and full-map surfel association using position, normal and color. See [Splat-SLAM](https://github.com/google-research/Splat-SLAM), [StreamSplat](https://github.com/DSL-Lab/StreamSplat) and [XFeat](https://github.com/verlab/accelerated_features). Optional XFeat weights are verified at startup and acquired by the setup script. Estimated depth never deletes existing geometry by ray carving. Residual drift and previously established double layers can remain.

1. **Visual tracking.** Camera2 sends RGS3 JPEGs with intrinsics and timestamps. The first tracked frame defines the map. Forward and backward optical flow, PnP with RANSAC, and a bounded set of ORB keyframes estimate the camera trajectory. A failed pose freezes map updates.
2. **Metric fusion.** With optical depth `z` in metres, the camera-space position is `((u−cx)z/fx, −(v−cy)z/fy, −z)`. The corrected pose maps it to world space. RGB intrinsics determine colour samples. Spatial and confidence checks, followed by reprojection against earlier observations, reject inconsistent measurements. Voxels combine positions, colours, normals and scales. Only measured depth supplies evidence for removing obsolete geometry.
3. **Indoor depth.** [Depth Anything V2 small indoor ONNX](https://huggingface.co/Rishabh12j/depth-anything-v2-metric-indoor-small-ONNX) predicts depth. The PC aligns scale against keyframe correspondences and reprojects compatible measurements. Ray-based removal is disabled with estimated depth.
4. **Rendering and export.** Compute shaders cull unseen sides and sort visible Gaussians back to front for blending. Each viewer receives independent 960×640 JPEGs. The binary little-endian PLY includes all selected points, estimated positions, normals, degree-zero spherical harmonic colours, opacity logits, log scales and quaternions. Use a Gaussian viewer that accepts degree-zero SH.

This is online monocular reconstruction. There is no offline multiview training or global loop closure. Reflective or transparent surfaces, weak texture, occlusion and rapid movement can leave gaps or duplicates. Voxel size describes grid spacing, not measurement accuracy.

## Controls and scan settings

The UI uses Chinese labels. **跟随** (follow) remembers your angle relative to the phone. **自由** (orbit) remembers an independent centre. Drag with one finger or the left mouse button to rotate. Pinch or scroll to zoom. In orbit, double-tap a visible surface to centre it and pan with two fingers or the right mouse button. **复位** resets only the active view. Scan the back of an object physically to see that side.

Choose **档位/范围** on the phone or **重建精度** on the PC. An empty map changes immediately. An existing map keeps its grid until a new map starts. Selecting the current preset again cancels a pending change.

|Preset|Initial voxel|Normal / live capacity|Suggested use|
|---|---:|---:|---|
|流畅 Fast|12 mm|2M / 240k|Moving quickly|
|均衡 Balanced (default)|8 mm|2M / 320k|General scanning|
|高清 High|5 mm|3M / 360k|Rooms and furniture|
|精细 Ultra|3 mm|4M / 400k|Slow close-ups|

- **Normal mapping** accumulates points and coarsens the grid when full. High and Ultra reproject up to 5 and 8 historical depth frames. Ultra may warm up for five frames or 450 ms. Preview sampling is capped at 400k points.
- **实时模式** (live mode) clears the map on entry after confirmation. A sphere follows the real phone. **保留半径** sets its radius from 1 to 16 m, default 5 m. Shrinking deletes distant points on the next valid depth update. Increasing the radius cannot recover them. Turning live mode off keeps the remaining points.
- **采集距离** limits new optical depth to 1.5, 3, 5 or 8 m. For a tabletop item try 1.5 m. In orbit, centre the item and set **选区半径** to 50 cm. This limits preview, future capture and export. Return to **全图** to reveal previously hidden points. Rescan any surfaces missed during selection.
- **历史设备** lists up to ten successful pairings. The phone stores the encrypted code per address and port only after both channels connect. Selecting an entry requires a separate connect action.

If pairing fails, check the final IPv4 octet and use **测试网络** to open the PC's `/health` endpoint on the phone. Check guest Wi-Fi isolation, VPN and firewall settings. If points stop growing, check depth and tracking, then return to a previously scanned textured area. Export before starting a new map. **Diagnose.cmd** records 60 local status samples under `builds/`.

## Build from source

Run from the repository root in Windows PowerShell. The first two commands and `.\Start.cmd` suffice for the web server. For a complete build, install the .NET 8 SDK, JDK 17, Android SDK Platform 35 and Build Tools 34.0.0. Set `JAVA_HOME` and `ANDROID_HOME`. The initial Gradle build needs internet access and uses your own debug signing key.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r backend/requirements.txt
.\.venv\Scripts\python -m pip install ziglang==0.13.0
.\.venv\Scripts\python scripts/build_native.py
.\android\build.ps1 -Lint
.\.venv\Scripts\python scripts/publish_apk.py
.\scripts\build_desktop.ps1
.\.venv\Scripts\python scripts/package.py --desktop
.\Start.cmd --check-gpu
```

The bundle is written to `builds/LiveScan-Desktop.zip`. Without the DLL, fusion uses NumPy. Set `RGSCAN_NUMPY=1` to force the reference path. Without the Android build, build the matching 3.1 client. The QR installer serves `builds/LiveScan.apk`.

[Tests](docs/TESTING.md) · [Frame protocol](docs/shared/PROTOCOL.md) · [API](docs/shared/API.md) · [Coordinates](docs/shared/COORDINATES.md) · [Android](android/README.md)
