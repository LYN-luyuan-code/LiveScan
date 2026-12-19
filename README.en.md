# LiveScan

[简体中文](README.md) · **English** · [Download v3.7.0](https://github.com/LYN-luyuan-code/LiveScan/releases/tag/v3.7.0) · [Build from source](#build-from-source) · [Tests](docs/TESTING.md)

LiveScan 3.7 accepts a Windows USB camera, an RTMP stream or phone video. Supported phones can capture front and rear views simultaneously. The rear camera remains the default, including for older Android 3.1 clients. The PC estimates depth and motion from JPEGs, timestamps and camera intrinsics. The phone can also send a gravity reference and stable acceleration samples. No ARCore installation is needed. Distances, scale and exported positions are estimates.

## Windows desktop console

1. Install [Python 3.12 x64](https://www.python.org/downloads/windows/) with the py launcher, [.NET 8 Desktop Runtime x64](https://dotnet.microsoft.com/download/dotnet/8.0) and a compatible graphics driver. Extract the [Windows ZIP](https://github.com/LYN-luyuan-code/LiveScan/releases/download/v3.7.0/LiveScan-Desktop.zip) to a new writable folder. Double-click **LiveScan.exe** at the top level. Keep the DLL, JSON files and subfolders together.
2. In **环境** (Environment), choose **安装基础环境和模型** to install dependencies and model weights. CUDA installation and the GPU self-test are optional. Stop services using this installation before updating its dependencies, or extract a separate copy. For PC video, you can select a trusted static ffmpeg.exe with DirectShow and RTMP support here.
3. Choose the inference mode in **总览** (Overview) and click **启动服务**. The default port is 8765. Select 8766 to run alongside an existing installation. Switching ports changes only which service the console manages. For a phone, scan the installation QR code and use the phone to grant permission, select lenses and start scanning. For USB, RTMP or a simulated scene, open **采集** (Capture).
4. Open the preview. Use **建图** (Mapping) to set quality, live mode, retention radius and capture distance. Double-click a point in orbit view before applying a spherical region. Enabling live mode clears the map. Reducing the retention radius can remove points on later accepted frames. Both actions require confirmation. Stop capture and export a PLY or wait for refinement to export a GLB.
5. **详情** (Details) shows the dual cameras, IMU, visual tracking and GPU status. Test connectivity by QR or record about 60 seconds of statistics to JSONL. Closing the GUI leaves the service and any ongoing capture running. Export before shutting down the service.

![Windows console showing an isolated synthetic scene and the event log](docs/desktop.png)

**运行日志** (Log) keeps the last 500 events. Newest events appear first. Copies and exports use chronological order. Filter by severity, pause scrolling, copy or export the filtered text, or clear the on-screen list. Pausing scrolling keeps collection active. Desktop-launched services store timestamps, process IDs and fixed event codes in two rotating files per port under `builds/logs/`, up to 128 KiB each. Clearing the list leaves these files in place. Logs omit pairing codes, stream URLs, images and raw command output. Older services supply only the status information they already expose.

## Scan from a USB camera or RTMP

Prepare Python 3.12 as described in [Deployment](#deploy-and-make-your-first-scan). PC capture also requires a [Windows FFmpeg build](https://ffmpeg.org/download.html#build-windows) with [DirectShow](https://ffmpeg.org/ffmpeg-devices.html#dshow) and [RTMP](https://ffmpeg.org/ffmpeg-protocols.html#rtmp) support. Place `ffmpeg.exe` in the extracted `builds` folder or add it to PATH before launching. FFmpeg and model weights are separate downloads.

**Keeping an existing scan** — Extract 3.7 to a new writable directory, double-click **LiveScan.exe**, select **8766** and start the new service after setup. This keeps the service on 8765 running. The browser-only alternative is **Start-Inputs.cmd**, which opens the [local input panel](http://127.0.0.1:8766/?input=1).

|Source|Steps|
|---|---|
|USB camera|Allow Windows desktop apps to access the camera. Close other apps using it. Click **刷新** (Refresh), select the camera, then **开始采集** (Start).|
|RTMP push|Select **接收 RTMP 推流** and click **开始接收**. Start publishing within two minutes. In OBS, use the custom server `rtmp://127.0.0.1:1935/live` and stream key `scan`. H.264 is recommended. For another device, select the PC’s private network interface and copy the address shown. The listener accepts one unauthenticated stream. Use only on a trusted LAN.|
|RTMP pull|Start publishing to your relay first. Select **拉取 RTMP**, paste a live URL such as `rtmp://192.168.1.2/live/camera` and click **开始拉流**. Use localhost or a private IPv4 address. Omit credentials and private stream keys.|

Move the camera slowly around a stationary subject, keeping consecutive views mostly overlapping. Enter the lens’s horizontal field of view (default 65°). Capture uses video only and scales the longer edge to at most 720 pixels. It samples up to 10 fps by default and drops stale frames. The PC estimates intrinsics from the image center and field of view, then applies the same RGS3 visual tracking, depth estimation and fusion used for phone images. Incorrect field of view, digital zoom and motion blur can distort the geometry. A fixed viewpoint cannot reveal hidden surfaces.

Closing the panel keeps capture running. **暂停** pauses mapping while keeping the preview live. **继续建模** resumes. **停止** releases the camera or stream and preserves the map. Export the PLY or wait for refinement to export a GLB. Confirm **清空电脑地图** only after saving the model. Each map has a single source. Disconnect the phone and start with an empty map before enabling PC capture. If you tried the demo, confirm **清空模拟场景** in the input panel to clear the simulated scene.

## Scan with both cameras

Android 3.5.1 draws the front inset directly from the local camera once dual capture is approved. The inset confirms video availability. An older service may still accept only the rear view. For dual fusion, use the address and pairing code shown by the 3.7 workbench, use port **8766** for a parallel service and keep PC capture idle.

1. Use the Windows 3.7 bundle and Android 3.5.1-debug on a trusted LAN. Save any earlier model before restarting its service. A restart loses the in-memory scan. Both views are transmitted, so keep faces and private material out of view.
2. Pause the scan and tap **镜头 → 前后双摄 · 同时建模 → 开启双摄**. This requires Android 11 or later, an advertised concurrent camera pair, compatible REALTIME timestamps and YUV streams. Phones without this combination can use the rear camera.
3. Tap **开始** and hold still briefly. Record a textured, stationary area with the rear camera. Slowly turn in place about halfway around until the front inset shows that same area. Continue turning a few degrees until **已合入同一地图** appears. Keep the front camera unobstructed. After a pause, reconnection or lens change, repeat calibration.
4. **等待帧同步** means the exposures are too far apart or missing. **标定中** needs more common features. For **前摄待定位**, point the front camera back at a mapped area. In these states only verified rear observations can enter the map. Loss of the primary pose suspends fusion and pruning.

**Registration.** Each camera supplies its own intrinsics and unmirrored image. The PC pairs exposures within 20 ms and matches the front view to earlier rear keyframes. At least three consistent observations with a change of viewpoint establish the relative rotation and optical center offset. Each later prediction must agree with independent image matches, reprojection and depth scale. The two views share one map. Stable surfaces absorb matching samples and conflicting samples are filtered out. During post-scan refinement both members of a pair receive the same world correction. Motion, sparse texture and monocular scale drift can still leave seams or gaps.

**Accelerometer correction.** In either mode, the first valid visual pose can use gravity or a stable accelerometer sample to set vertical. Further stable measurements correct roll and pitch by at most 0.25° per accepted frame. The system uses vision for heading and translation. It ignores stale or rapidly changing samples. See the [protocol](docs/shared/API.md) for field definitions.

![Synthetic balls, floor and wall in the follow view](docs/preview.jpg)

*The project renderer produced this view from synthetic RGB-D frames. The arrow and grid are preview overlays.*

## Capture a textured object

Use normal accumulation with the High preset and OpenGL 4.3. Keep the lens fixed, move around a static subject with substantial overlap, revisit the starting view, and capture more angles at another height. For a small object, try a 1.5 m range and lock a sphere around the subject in orbit mode.

Tap **停止** (Stop) on the phone. Both viewers switch to textured triangles after the PC adjusts keyframe poses and builds the surface. Save **GLB** before resuming or changing the region. The original Gaussian PLY remains available. Balanced, High and Ultra require at least three useful views. High and Ultra check colors across nearby views. Fast and live mode keep the Gaussian preview. A maximum of 128 views stay in memory. Reflective or occluded areas, low texture and long paths may produce gaps, seams or drift.

## Deploy and make your first scan

1. **PC** — Use Windows x64, a recent NVIDIA driver and [64-bit Python 3.12](https://www.python.org/downloads/windows/) with the Windows `py` launcher. The optional desktop console requires the [.NET 8 Desktop Runtime x64](https://dotnet.microsoft.com/download/dotnet/8.0). The browser UI works without .NET.
2. Extract **LiveScan-Desktop.zip** into a writable directory or [build from source](#build-from-source). The bundle includes the Windows console, native DLL, web UI and Android 3.5.1-debug APK.
3. **Start** — Double-click **LiveScan.exe** and follow the desktop steps above. Initial Python setup needs internet access. For a browser-only session, run **Start.cmd** or **Start-AI.cmd** after CUDA setup. Keep that terminal open and use the [local workbench](http://127.0.0.1:8765/). For a synthetic GPU test, choose **环境 → 显卡与渲染自检** or run `.\Start.cmd --check-gpu` in PowerShell.
4. **Phone** — Use Android 8.0+ with camera permission. On the same trusted LAN, scan the QR code under **总览 → 扫码安装手机端** or **连接手机** in the web UI to install the 3.5.1 debug build. Use **补光** for the torch in dim light.
5. **Pair** — In 实时高斯, enter the PC's LAN IPv4 address, port (default 8765) and pairing code in separate fields. Press **连接** (connect). Wait for both upload and preview channels to come online, then tap **开始** (start). Move slowly sideways across a well-lit, textured surface. Watch the tracking indicator and point count. Move back to a known view after tracking loss.
6. **Save** — **暂停** pauses capture and **开始** resumes it. **停止** stops upload and retains the map in memory. Choose **全图** (whole map) before **导出模型 .ply** or **导出 PLY** to save all retained points. **重置** (reset), enabling live mode and shutting down the server discard unsaved data. After exporting, stop the service from **总览**. For command-line launches, use Ctrl+C in the corresponding terminal.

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

Select an available rear camera or zoom setting using the phone’s 镜头 control. Pause and drain uploads before changing it. Point back to an overlapping scanned area and resume. New maps use a valid gravity reference when available. Fine quality presets increase neural depth inference resolution.

## How reconstruction works

On supported CUDA GPUs, version 3.7 uses Metric3D V2 Small and the JPEG focal lengths to estimate camera-scale depth. Setup downloads and verifies its optional 76 MB model. CPU or a missing model uses Depth Anything V2. Select `$env:RGSCAN_DEPTH_MODEL='depth-anything'` before startup to use the earlier model. The selected model is fixed during reconstruction.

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

The bundle is written to `builds/LiveScan-Desktop.zip`. To keep an existing QR installer intact, skip `scripts/publish_apk.py` and run `python scripts/package.py --desktop --versioned`. This verifies the Android build and writes the ZIP, APK and SHA256SUMS.txt to `builds/LiveScan-3.7/`. Without the DLL, fusion uses NumPy. Set `RGSCAN_NUMPY=1` to force the reference path. Without the Android build, build the matching 3.5.1 client. Desktop launches prefer the verified versioned APK when available. Regular web launches serve `builds/LiveScan.apk`.

[Tests](docs/TESTING.md) · [Frame protocol](docs/shared/PROTOCOL.md) · [API](docs/shared/API.md) · [Coordinates](docs/shared/COORDINATES.md) · [Android](android/README.md)
