# Windows 3.7 · 2026-12-19

桌面与工具使用低优先级单核进程，临时工程和随机回环端口。未对现用的 8765 服务进行启停、清图、模拟或性能测试。文档里的桌面图来自合成场景。

|验证|执行方法|结果|
|---|---|---|
|首次安装|空临时目录，复制安装脚本与后端源码，使用桌面调用的 `py -3.12 scripts/desktop_tools.py base`|新建虚拟环境、联网安装基础依赖和 ONNX Runtime，下载并校验室内及 XFeat 权重，CPU 推理自测通过。此测试约 10 分钟，时间受网络和低优先级影响。|
|全量回归|`python -m pytest -q --tb=short`，启用正常 GPU 路径|196 项全部通过，未跳过。下方分组测试与本行存在重叠。|
|安装包|`python scripts/package.py --desktop --versioned`，解压后用已有 Python 依赖运行 `python -m tests.distribution --isolated`、`python -m tests.pc_preview`|ZIP 的 198 个文件通过校验。根目录 LiveScan.exe 与 .NET 依赖一致。配对、安装和诊断二维码、下载的 APK、重载及输入面板均通过。原安装包摘要不变。|
|桌面 GUI|`pwsh -NoProfile -File scripts/build_desktop.ps1`、`python -m tests.desktop_smoke`|构建成功。WPF 测试在内存中布局并点击真实控件，验证启动、安装及网络二维码、环境检测、输入、运行日志、确认与取消、模拟地图、三维预览、同连接选区及恢复全图、精度预设、导出、重新接入与确认启停。覆盖 1154 × 759 和 922 × 623 两个客户区。|
|后端和桌面工具|设 `RGSCAN_CPU_FILTER=1` 后运行下方 pytest 命令|68 项通过，8 项 GPU 用例按环境条件跳过。包含运行中禁止安装、事件日志过滤私密参数、不同 APK 目录和模拟安装顺序。|
|GPU 路径|移除上述变量后运行 `python -m pytest -q tests/test_filter.py tests/test_precision.py tests/test_desktop_tools.py tests/test_surfel_match.py`|30 项通过，含前述 8 项，两个数量有重叠。|
|电脑取景|`python -m tests.pc_stream`，NumPy 和 CPU 过滤|真实 FFmpeg 回环接收合成 320 × 240 H.264 流，模拟深度，8 帧、76,877 点。等待发布时释放端口、暂停、继续、停止和 PLY 通过。桌面 USB 使用模拟设备，桌面接收按钮使用模拟监听。实际拉流验证见 3.6。|
|显卡和手机链路|`python scripts/desktop_tools.py inspect`、同脚本 `gpu`、`python -m tests.kotlin_loop`、`python -m tests.android_samples` 以及加 `--cuda`|RTX 2080 合成帧 GPU 降噪、复扫、排序和原生融合通过。隔离双通道通过。CPU 与 CUDA 样例分别创建 47,350 和 19,972 点，均完成两视角和 PLY 检查。沿用 Android 3.5.1-debug。|
|单摄回放|`python -m tests.vision_replay builds/vision-xyz.tgz --frames 24 --stride 2 --cpu --depth-score --render-every 6`|TUM fr1/xyz、CPU FP32。12 个位置的轨迹 RMSE 5.82 cm，3 个评分帧的光轴深度绝对误差中位数再取中位数 63.54 cm。短片段不能衡量长时漂移。模拟压暗的单独结果见 3.6。|

```powershell
python -m pytest -q tests/test_desktop_tools.py tests/test_desktop_service.py tests/test_pc_input.py tests/test_system.py tests/test_vision.py tests/test_dual.py tests/test_surface.py tests/test_live.py tests/test_filter.py tests/test_precision.py
```

**未验证**　本轮没有连接手机和实体 USB 设备，未验证手机前摄并发、小窗方向、真实 IMU 时序、实拍拼接、实物测距及跨机推流。未在干净系统重装整套 CUDA 组件或运行长时间游戏并发压力测试。

# Windows 3.6 和 Android 3.5.1 · 2026-12-19

保留原服务与安装入口。使用独立进程、临时目录或随机回环端口，低优先级单核执行。以下采集结果只用于功能验证。

|范围|复现方法|结果|
|---|---|---|
|输入管理与场景隔离|`python -m pytest -q tests/test_pc_input.py tests/test_desktop_service.py tests/test_system.py tests/test_dual.py tests/test_vision.py`，设 `RGSCAN_CPU_FILTER=1`|35 项通过。覆盖本机来源限制、拒绝错误地址与过期操作、手机与电脑互斥、确认清图和暂停取景。|
|参考实现|另设 `RGSCAN_NUMPY=1`，运行上行的 test_pc_input、test_vision、test_dual|16 项通过。测试与前一行有重叠。|
|RTMP 接收|`python -m tests.pc_stream`，FFmpeg 生成 320 × 240 的 H.264/FLV，使用模拟平面深度|等待推流期间停止并立刻复用端口成功。接收后建图 8 帧，76,863 点，暂停、恢复、停止及 PLY 导出通过。|
|RTMP 拉取|独立 MediaMTX v1.22.1 仅在回环地址监听，开放 live/scan。执行 `python -m tests.pc_stream --relay-port <端口>`|先推送合成流，等待首个关键帧后拉取，8 帧，77,996 点。暂停、恢复、停止及 PLY 导出通过。首次测试抢在发布端就绪前拉取失败，等待发布进度后复测通过。|
|桌面与网页|`pwsh -NoProfile -File scripts/build_desktop.ps1`、`python -m tests.desktop_smoke`、`python -m tests.pc_preview`|WPF 编译和隔离启停通过。Edge 验证本机入口、模拟场景清除、模拟 USB 预览、非法 URL、暂停和继续、保留模型、取消和确认清图，检查 1000 × 680 与 390 × 844 布局。|
|Android|`pwsh -NoProfile -File android/build.ps1 -Offline -Lint` 和 `python -m tests.kotlin_loop`|3.5.1-debug（15），83 项 JVM 测试通过。Lint 0 错误、10 警告，验签、对齐与双通道回环通过。|
|RGS3 样例|`python -m tests.android_samples` 和同一命令加 `--cuda`|CPU 47,350 点，RTX 2080 CUDA 19,972 点，均通过两视角与 PLY 检查。点数不能代表几何精度。|
|解压验证|`python scripts/package.py --desktop --versioned`，解压至临时目录，使用已安装依赖执行 `python -m tests.distribution --isolated` 和 `python -m tests.pc_preview`|扫描安装与诊断二维码、下载 APK、配对、重新加载和输入面板均通过。比对 ZIP、独立及二维码 APK 的 SHA-256。未覆盖现用二维码文件。|

### 短回放与限制

- TUM fr1/xyz 单摄回放运行 `python -m tests.vision_replay builds/vision-xyz.tgz --frames 24 --stride 2 --cpu --depth-score --render-every 6`。Depth Anything V2 FP32，12 个位置的轨迹 RMSE 为 5.82 cm，3 个评分帧的光轴深度绝对误差中位数再取中位数为 63.54 cm。更短的 6 帧预检未达到轨迹评分所需数量。
- **模拟压暗**在相同命令后加 `--dim`。12 个位置的轨迹 RMSE 为 3.79 cm，3 帧的光轴深度误差按同一统计方法为 43.10 cm。样本很短，不能据此推断暗光效果或实物测距精度。
- **真机**未连接 Android 设备，Windows 未枚举到 USB 视频设备。没有验证前后摄实际并发、小窗方向、传感器同步、实拍拼接及 USB 硬件取景。RTMP 已验证本机传输，未测试外部 OBS 设备、跨机防火墙或公网。未做完整安装环境首次下载、长时间压力测试与游戏并行帧率对比。

此前 3.5 的合成双摄与长序列成绩见下文。

# LiveScan 3.5 · 2026-12-19

## 前后双摄与倾角校正

本轮使用隔离进程、合成帧和公开单摄回放。未连接 Android 真机。所有深度、轨迹和压暗数据只对应下表列出的输入。

|输入|条件与命令|测得结果|
|---|---|---|
|合成双摄转身| `python -m tests.dual_turn`，2 m 圆柱面，给定正确的光轴深度，独立焦距 215 / 226 px，相对角 179.3°，偏移 (38, 7, 11) mm，前摄晚 8 ms。无初始地图或位姿输入|82 对图像中 52 帧标定、3 帧未接纳前摄、27 帧前摄融合，9 个配对视角存入纹理缓存。已接纳的前摄光心误差中位数 3.92 mm、角度误差中位数 0.13°。所有地图点到圆柱的径向误差中位数 0.41 mm、P95 1.02 mm。初版曾将转动误判为平移，加入短时视线旋转复核后通过。该合成输入不能衡量网络测距或手机实拍水平。|
|合成错位、失跟和惯性| `python -m pytest -q tests/test_dual.py tests/test_surfel_match.py tests/test_surface.py`，另有已知反向历史关键帧及 2 m 平面注入|15 项通过。覆盖错误绑定、20 ms 边界、失跟不裁剪、前摄错移 35 px 拒融、倾角限幅、重叠面抑制，以及纹理配对保持相对位置和后摄跟随。|
|TUM fr1/xyz 单后摄|见下方命令。RTX 2080，CUDA FP16，均衡，399 帧，无 IMU 和前摄|在线轨迹 398 个评分位置 RMSE 5.82 cm。57 个入选视角轨迹 RMSE 4.39 → 4.24 cm，608 个重访对 RMSE 4.84 → 4.32 cm。100 帧光轴深度绝对误差的帧中位数再取中位数为 29.93 cm。精修 13.01 秒，373872 个三角面。|
|模拟压暗|同一公开序列前 90 帧，`--dim`|在线轨迹 RMSE 6.43 cm，23 个评分帧光轴深度绝对误差的帧中位数再取中位数为 37.62 cm。未使用暗光实拍。|
|合成纹理环绕| `python -m tests.surface_orbit`，已知盒面深度并人为施加漂移|49 个视角，校正后首尾位置差约 0.17 mm，顶点到最近盒面平面距离中位数 7.83 mm、P95 16.26 mm。|

~~~powershell
python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --surface --render-every 6 --depth-score --output builds/desk35
python -m tests.vision_replay builds/vision-xyz.tgz --frames 90 --dim --depth-score --render-every 6
~~~

## 兼容与交付

- `python -m pytest -q` 184 项通过。另行设置 `RGSCAN_NUMPY=1` 后同命令 160 项通过，24 项专项跳过。包括 test_vision、test_filter、test_sides、test_live、test_revisit、test_loop、test_metric_depth 和 test_learned。未变更原生 DLL。
- `pwsh -NoProfile -File android/build.ps1 -Offline -Lint` 构建 3.5-debug（14），79 项 JVM 测试通过。签名、对齐、入口与版本检查通过。Lint 无错误，10 条警告，涉及屏幕方向、备份、无障碍、自定义视图与本地化。
- `python -m tests.kotlin_loop`、`python -m tests.android_samples`、`python -m tests.android_samples --cuda` 均通过。Kotlin 在隔离连接上发送两路合成图及加速度。相同方向图像不满足外参条件，保持前摄零入图。样例 CPU 与 CUDA 两视角预览及 PLY 通过。
- `pwsh -NoProfile -File scripts/build_desktop.ps1`、`python -m tests.desktop_smoke` 与 `python -m tests.preview` 通过。桌面验证使用临时目录与独立端口。分发使用隔离副本运行 `python scripts/publish_apk.py` 和 `python scripts/package.py --desktop`，避免替换原服务提供的 APK。
- 为降低游戏期间的负载，本轮未再运行 `python -m tests.quality`、`python -m tests.dense --preset ultra`、长时压力测试、`python -m tests.surface_preview`、`python -m tests.distribution --isolated`。未做解压后首次下载模型、实机 Camera2 并发、前摄方向、双摄时钟、IMU 动态精度、发热、真机重影、真实物体测距或 Keystore 验证。

# LiveScan 3.4 Windows · 2026-12-19

## 采集结束后的纹理重建

参考 [VIGS-SLAM 项目](https://vigs-slam.github.io/)、[代码与依赖](https://github.com/cvg/VIGS-SLAM)和[论文第 3、6 节](https://arxiv.org/html/2512.02293v2)的关键帧图、闭环及最终优化思路。论文演示用手机采集 RGB 和 IMU，电脑 RTX 5090 计算。本项目独立实现纯视觉方案，保留 RGS3、首帧重力和原高斯预览。无连续 IMU、DROID 网络或可微高斯训练。

保留最多 128 个有效视角，按移动、旋转和覆盖筛选。RootSIFT 检索旧视角，双向 PnP、光流或多对时间相近的独立重访证据复核。相邻图像使用光流匹配、局部位姿与射线深度优化。固定首个视角，鲁棒迭代求解 SE(3) 位姿图后重新构建独立表面，原 PLY 不变。均衡、高清、精细最多取 64、81、100 张用于表面融合。高清和精细使用 GPU 对至多 4 个参考视角做 13 或 21 个候选深度的颜色与深度核对，缺少两份支持或视差时保留先验。GPU 在观测附近累积有符号差值，至少两视角有效才提取表面。Surface Nets 输出三角面，按法线、深度和清晰程度选取照片，遮罩未用纹理。网格步长受显存、场景范围和三角面预算限制。单目估计不会触发射线清除。

## 隔离公开回放

Windows RTX 2080 8 GB，CUDA FP16 Metric3D、XFeat、原生融合、正常累积。每六帧查看双视角。以下数值只比较同一次扫描缓存的同一批视角，参考轨迹在重建结束后评分，仅做刚体对齐。相隔超过 5 秒且参考位置相距不足 22 厘米的视角对用于重访相对位移 RMSE。首尾误差是估计位移与参考位移之差的长度，序列首尾未必同位。精修时间从结束采集算到网格生成，不含文件下载。采集部分沿用 3.3。

|TUM 公开输入|视角 / 重访对|轨迹 RMSE cm|重访 RMSE cm|首尾误差 cm|精修秒|三角面|
|---|---:|---:|---:|---:|---:|---:|
|fr1/xyz 均衡 399 帧|57 / 608|4.39 → 4.24|4.84 → 4.32|7.30 → 6.83|12.32|373872|
|fr1/xyz 高清 399 帧|60 / 650|6.69 → 5.25|7.63 → 4.78|12.82 → 6.51|15.84|823655|
|fr1/room 均衡 681 帧|128 / 135|59.19 → 47.35|50.34 → 23.16|64.92 → 71.66|23.09|279024|
|fr1/xyz 精细前 90 帧|11 / 1|4.12 → 4.16|4.31 → 4.12|4.31 → 4.12|4.05|489315|

**局限**　长房间首尾误差变大，54 帧暂停定位，观察到较多破洞和错层。桌面模型可辨认键盘、纸张及显示器，边缘仍有接缝。档位改变视角选取与采集路径，不能横比为精度保证。精细短测试只有一对重访。fr1/xyz 的在线估计深度每隔四帧对照光轴真值，均衡和高清分别 100 个样本帧，帧内绝对误差中位数的中位数为 29.93 cm、32.05 cm。精细短测试 23 帧为 33.74 cm。这些是采集时深度误差，未测最终网格绝对尺寸。3.4 未复测模拟压暗。未接入小米 14 真机。

在项目虚拟环境内执行以下命令，模型、公开回放输入、导出的网格和图片均留在分发包外。

~~~powershell
python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --surface --render-every 6 --depth-score --output builds/desk34f
python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --surface --render-every 6 --depth-score --preset high --output builds/high34
python -m tests.vision_replay builds/vision-room-rgb.tar --frames 681 --surface --render-every 6 --output builds/room34f
python -m tests.vision_replay builds/vision-xyz.tgz --frames 180 --stride 2 --surface --render-every 6 --depth-score --preset ultra --output builds/ultra34
~~~

## 模拟与回归

- `python -m tests.surface_orbit` 用 49 个合成视角绕纹理盒一圈，提供已知深度，注入约 15.80 cm 和 5° 漂移。高清图优化后首尾位置差 0.17 mm，旋转差在当前数值精度内为零。95224 个三角面，顶点到最近盒面所在平面的距离中位数 7.83 mm，P95 为 16.26 mm，6.28 秒。首尾有相同图像，此测试只验证闭环及网格代码，不能推断手机测距水平。
- `python -m pytest -q` 177 通过，`RGSCAN_NUMPY=1` 153 通过、24 项专项跳过。NumPy 开关影响高斯融合路径，纹理阶段仍需 OpenGL 4.3。第一次回归发现开始命令额外发送空白画面，修复后两条路径均复跑通过。
- `python -m tests.surface_preview` 使用隔离 Edge、合成平移平面和模拟查看端，GLB 下载、正反面 JPEG、重置通过。Khronos glTF Validator 2.0.0-dev.3.10 本机读取高清及精细 GLB，零错误、零警告，精细有一条非二次幂贴图尺寸提示。
- `python -m tests.kotlin_loop`、`python -m tests.android_samples` 及 `--cuda`、`python -m tests.preview`、`python -m tests.distribution --isolated`、`python -m tests.desktop_smoke` 均在隔离服务通过。WPF 覆盖构建、启停、质量、模拟图与预览，GLB 另由浏览器验证。未手动操作 WPF 保存对话框。
- `node --check frontend/app.js`、`python -m ruff check backend tests`、`git diff --check` 通过。未改安卓与原生 DLL。

# LiveScan 3.3 Windows · 2026-12-19

RTX 2080 8 GB，Windows 本机，隔离服务。3.3 加入可选 [Metric3D V2 Small](https://github.com/YvanYin/Metric3D) CUDA FP16，按实际 JPEG 焦距进行尺度校准。权重来自 [ONNX Community](https://huggingface.co/onnx-community/metric3d-vit-small/tree/ee63b95d92d2f629b3e019e88f57eea7c1e97d4b/onnx)，SHA256 4afcc0893dbb3c0c63e270f8bb24bfa63ccf2dc68ab9c0c3601fdae4f0aafd9b。参考 [LoopSplat](https://arxiv.org/abs/2408.10154) 的子图校正和 [Splat-SLAM](https://github.com/google-research/Splat-SLAM) 的旧视角验证。只在几何匹配支持时校正近期子图。更大的重定位可改正活跃位置，历史地图仍可能保留变形。

## 公开回放

运行 `python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --live --depth-score`，加 `--dim` 为模拟压暗。房间用 `python -m tests.vision_replay builds/vision-room-rgb.tar --frames 681 --live --render-every 2`。房间 RGB 隔帧取自 [TUM fr1/room 的公开镜像](https://huggingface.co/datasets/voviktyl/TUM_RGBD-SLAM/tree/main/rgbd_dataset_freiburg1_room)，681 张 PNG 逐个核验发布的 LFS SHA256。按 RGS3 使用 JPEG 和内参输入。参考位置用于事后刚体对齐，不调整尺度。fr1/xyz 每四帧取一次参考深度，按最近时间配对。评分统计 0.3 至 5 米范围内的有效重叠像素。深度图不输入建图服务。

|公开输入|轨迹 RMSE 3.2 → 3.3|暂停帧 3.2 → 3.3|轨迹评分帧数 3.2 → 3.3|
|---|---:|---:|---:|
|fr1/xyz 原亮度，399 帧|9.38 → 5.82 cm|3 → 0|395 → 398|
|fr1/xyz 模拟五分之一像素亮度，399 帧|9.90 → 7.44 cm|12 → 0|386 → 398|
|fr1/room 大范围，681 帧|78.49 → 62.61 cm|436 → 54|245 → 627|

- fr1/xyz 原亮度深度绝对误差的帧中位数统计为 50.36 → 29.93 cm，分别配对 99、100 个参考深度帧。模拟压暗新版为 41.38 cm。深度误差衡量光轴距离，不代表实物尺寸或表面模型误差。
- fr1/xyz 原亮度执行 3 次子图校正，共移动 180,095 个已有体素条目并合并 49,744 个重合体素。回环合并与实时距离淘汰分开。房间回放的覆盖率更高，遍历仍有较大误差，且未触发历史子图校正。两版本轨迹评分的可用帧不同，房间指标不能解释为共用轨迹段上的精度提升。
- fr1/xyz 原亮度新版处理 P50/P95 为 71.5/129.8 ms，每帧含双视角 JPEG 为 81.8/141.0 ms。3.2 同次复测处理为 64.9/124.9 ms，含双视角 78.7/138.2 ms。未包含手机、无线网络和实际显示。
- 模拟压暗只有编码前的像素变化，未观测手机暗光噪声或补光。未在小米 14 实机复测。单目尺度和长程漂移仍需实测。

## GPU 去重与兼容性

- `python -m tests.surfel_benchmark` 用 1,440,930 个合成地图点比较 RTX 2080 全量复制与增量复制。两条路径匹配 930 个样本，稳态每帧代表性上传行数 1,440,930 → 7,975，关联时间中位数 32.50 → 9.21 ms。此处只测 GPU 表面关联小节。
- `python -m pytest -q` 172 项通过；`RGSCAN_NUMPY=1` 148 项通过、24 项硬件专用跳过。覆盖变焦、重力、颜色与法线关联、回环校正与保留半径、镜像行移动、深度尺度与部分支持、PLY 兼容性。
- `python -m backend.indoor --cuda`、`python -m tests.kotlin_loop`、`python -m tests.android_samples --cuda` 和 CPU、`python -m tests.distribution --isolated`、`python -m tests.desktop_smoke`、`python -m tests.preview` 均通过。Android 保持 3.1-debug (13) 及原签名和 SHA256。
- `python -m tests.quality v33`、`python -m tests.dense`、`python -m tests.dense --preset ultra`、`python -m tests.live --full --preset ultra`、`python -m tests.rescan --gpu` 通过。旧 RGS2 合成的 `python -m tests.benchmark 60 --live` 输入 29.78 FPS，双视角 29.80/29.81 FPS，系统 GPU 利用率样本中位数 14%、峰值 30%，系统显存 3166 MiB，含后台和隔离测试程序。该压测不执行纯视频推理。
- `scripts/build_desktop.ps1 -Shortcut` 生成桌面 3.3，`node --check frontend/app.js`、`ruff check` 和 `git diff --check` 通过。权重、公开数据、密钥和现场图保留在分发包外。正式服务确认空图和无采集端后启动 3.3，健康检查与 Metric3D CUDA 状态正常。

---

# LiveScan 3.2 Windows · 2026-12-19

参考 [Splat-SLAM](https://github.com/google-research/Splat-SLAM) 的多视图定位和回环思路，[StreamSplat](https://github.com/DSL-Lab/StreamSplat) 的在线重建，以及 [XFeat](https://github.com/verlab/accelerated_features) 的学习型特征。实际采用 [XFeat 骨干 ONNX](https://github.com/Kazuhito00/XFeat-Image-Matching-ONNX-Sample/tree/6eb24aad8997243881f275a5963acc5d19f7c332/onnx_model)，SHA256 1fd5874d8503836452a2317cd90c93dabf599df77d35a24bf23cdcda8039fd29。固定 512 方形输入与自有坐标恢复、NMS、描述子插值；已纠正首个转换模型的横向缩放错误。未移植上述高斯系统的完整代码或训练权重。Android 保持 3.1-debug(13)。

## 公开回放

沿用 TUM fr1/xyz 399 RGB 帧，26.54 秒，均衡档、5 m 实时模式、RTX 2080 CUDA FP16、双视角。python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --live 及 --dim。

|输入|3.1 轨迹 RMSE|3.2 轨迹 RMSE|暂停帧|AI 参与帧|联合关键帧|重定位帧|新样本重复表面关联|
|---|---:|---:|---:|---:|---:|---:|---:|
|原亮度|10.84 cm|9.38 cm|3|49|39|7|4,245,089|
|模拟压暗|9.90 cm|9.90 cm|12|0|0|0|5,906,610|

弱光回放未被新 AI 位姿更新接纳，沿用原定位；正常亮度轨迹误差下降约 13.5%。两次均保留 320,000 点，关联是跨帧累计次数，不是删除或独立体素个数。并发回归时处理 P50/P95 为 79.7/176.2 ms、67.4/132.2 ms，双视角 92.9/195.7 ms、81.3/147.6 ms。此前同一 3.2 试跑 25 次 GPU 样本总显存峰值 2695 MiB、利用率中位数 10%、峰值 27%，采集和回归并发影响测量。未测满图 RGS3 实际 Wi-Fi 帧率、实物尺寸、长距离闭环和真机弱光。没有全局历史地图非刚性校正，旧错层仍可能保留。

## 模拟与回归

- tests/test_surfel_match.py 验证 GPU/NumPy 同一 930 点稳定表面及 2.5 cm 偏移的重复层，至少 90% 新样本被关联，同时保留异色、反向法线、远处分层和裁剪范围约束；原地图读保护。tests/test_learned.py 验证 XFeat 坐标和联合位姿。
- python -m pytest -q 164 项通过；RGSCAN_NUMPY=1 141 通过、23 条硬件专用跳过。tests.kotlin_loop 隔离双端通过（连接关闭有 WinError 10054 回调警告），tests.android_samples --cuda 与 CPU 通过；tests.distribution --isolated、tests.desktop_smoke、tests.preview、tests.quality v32、tests.dense、tests.dense --preset ultra、tests.live --full --preset ultra 均通过。3.2 桌面快捷方式构建通过；RGS3、重力协商和 PLY 保持兼容。
- 正式实例已自行变为 idle、scanner=false、空图。按用户授权和 desktop_service.py 安全校验停止原进程，启动 3.2 --ai，health、feature_engine=xfeat 与 RTX 2080 正常。

---

# LiveScan 3.1 · 2026-12-19

## 纯视觉定位与焦段回归

- 新增相机内参归一化光流、跨关键帧三维锚点（通过局部相机坐标变换保持三维位置）、重定位约束。匹配变焦相机前先按内参重映射重叠区域。重力参考按 gravity_controls=1 协商，与下一帧序号和时间匹配，只对首个有效视觉帧应用。
- RTX 2080 CUDA FP16 四档模型输出长边分别为 252、336、392、448 像素（以前统一为 336 像素），对应最大融合栅格边长 224、320、384、448。CPU 采用较低推理分辨率。合成静态 RGS3 安卓样例，CUDA 67,787 点（3.0 为 48,706 点），CPU 47,350 点，两个视角和 PLY 检查通过。点数反映样本密度，不是测距精度。

## 公开序列和模拟压暗

沿用下文 TUM fr1/xyz 399 帧（26.54 秒）、仅 RGB、均衡、实时半径 5 m、CUDA FP16，终帧 320,000 点。运行 python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --live 及 --dim。与上一版本同样进行刚体配准后的轨迹绝对误差评分，真实参考轨迹未参与定位。期间 Android 离线构建、回归等并发，耗时受系统负载影响，不能用来估计独占扫描速度。

|输入|暂停帧|融合帧|参考匹配帧|轨迹 RMSE|处理 P50/P95|双视角 P50/P95|
|---|---:|---:|---:|---:|---:|---:|
|原亮度|5|389|393|10.84 cm|86.0/201.3 ms|104.1/217.6 ms|
|模拟压暗|12|382|386|9.90 cm|62.8/120.5 ms|76.8/141.3 ms|

3.0 原亮度 10.9 cm、模拟压暗 11.7 cm。轨迹误差仍存在，单一短序列不是实际尺寸误差、长距离漂移或真机弱光结果。回放无新的重力传感器数据，不能用该回放验证小米传感器方向。

## 联调和构建

- python -m pytest -q 为 160 项通过；RGSCAN_NUMPY=1 再运行，138 项通过、22 项硬件专用跳过。包含重力无独立 ACK、错帧忽略、首帧接受、旧图保护、人工焦距切换的测试。
- python -m tests.kotlin_loop 验证生产 Kotlin Link 与两台隔离服务、gravity_controls=1、level_source=gravity，9 帧、8 帧融合、49,148 点；python -m tests.android_samples --cuda 和默认 CPU 双视角及 PLY 通过（上文数据）。
- Android 3.1-debug (13) 执行 android/build.ps1 -Clean -Offline -Lint，随后 -Offline -Lint，74 项 JVM 通过、Lint 0 错误 10 警告。签名与旧版一致，apksigner、zipalign、aapt、APK SHA256 核验通过。APK 1,623,148 字节，SHA256 fbf1373ba1671b4ef75071b7138de6031469636c8f5c3821621252bc28f14b93。
- python -m tests.desktop_smoke（初次因启动超时，复测使用临时目录的实际室内权重并通过）、tests.preview、tests.distribution --isolated、tests.quality v31、tests.dense、tests.dense --preset ultra、tests.live --full --preset ultra 均通过。旧 RGS2 合成全图 3,917,093 点与实时 400,000 点上限通过。node --check frontend/app.js、ruff check、git diff --check 通过；scripts/build_desktop.ps1 -Shortcut 成功更新快捷方式。
- 未在小米 14 安装新版，物理镜头开放情况、镜头畸变、预览方向、重力实际精度、切焦段后重定位、真机扫描速度和漂移仍需实机验证。

---

# LiveScan 3.0 · 纯视觉验证 / RGB-only verification

2026-12-19 · Windows x64 · Python 3.12 · RTX 2080 8 GiB。使用独立实例，未向正式地图注入测试帧。各命令在项目根运行，Python 使用项目虚拟环境。未安装到小米 14，未实测相机内参、暗光噪声、补光、Android Keystore、无线时延、持续发热、实物尺寸或端到端帧率。

## 公开序列回放

取 [TUM fr1/xyz](https://cvg.cit.tum.de/data/datasets/rgbd-dataset/download#freiburg1_xyz) 的彩色图像与时间戳，使用 fr1 内参。下载 [原始归档](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_xyz.tgz) 放到 builds/vision-xyz.tgz。服务只接收旋转后的 480×640 JPEG 和 RGS3 元数据。参考位姿仅用于完成建图后的评分，没有输入传感器深度。再将同一组图像编码前的像素值整除 5 模拟变暗。该模拟不包含暗光相机的噪声、曝光和拖影变化。

```powershell
python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --live
python -m tests.vision_replay builds/vision-xyz.tgz --frames 800 --stride 2 --live --dim
```

26.54 秒，隔帧取样得到 399 帧。CUDA FP16、均衡档、实时半径 5 米、末帧均为 32 万点。处理耗时包括定位与融合，双视角总耗时另包含跟随、自由两张 960×640 JPEG，不含手机、网络和显示。每帧依次执行，没有按原速限帧。

|输入|暂停帧|融合帧|参考匹配帧|轨迹 RMSE|处理 P50 / P95|含双视角 P50 / P95|
|---|---:|---:|---:|---:|---:|---:|
|原亮度|0|398|398|10.9 cm|41.3 / 71.5 ms|52.5 / 83.0 ms|
|模拟压暗|15|379|383|11.7 cm|41.7 / 66.0 ms|52.7 / 74.5 ms|

仅匹配定位成功且离参考时间小于 30 ms 的相机位置。拟合刚体变换，不调整尺度。融合还受预热和有效点筛选影响。轨迹误差不代表物体尺寸、表面精度或其他房间表现。弱纹理或移动过快会失去跟踪，单目估计仍会漂移。没有接入 StreamSplat 权重。

## 隔离联调和模拟

- `python -m pytest -q` 原生路径 155 项通过。设置 `RGSCAN_NUMPY=1` 再运行，133 项通过，跳过 22 项硬件或原生专用测试。包含协议、暗帧、弱纹理、平移、恢复、旧图保护、视角、范围、重扫和档位测试。
- `pwsh -NoProfile -File android/build.ps1 -Clean -Offline -Lint` 生成 3.0-debug (12)，JVM 63 项通过，Lint 0 错误、10 警告。apksigner、zipalign、aapt、清单、DEX 和原生库检查通过，无 ARCore。APK SHA-256 为 `186ce54eafde28b1aa6f0ef16db369deb2e72a71d59d1b05f17b7d5b2edab095`。
- `python -m tests.kotlin_loop` 以 Kotlin 客户端、合成图案和固定深度测试两台隔离服务，9 帧输入，融合 8 帧，49,148 点。用安卓测试生成的 sample-v3.rgs3 重复静态图像，`python -m tests.android_samples --cuda` 和不加 --cuda 分别使用真实 ONNX 推理，48,706 和 48,827 点，两个独立视角、PLY 校验通过。
- `python -m tests.desktop_smoke` 验证启停、重启、档位、二维码和预览。另运行 `python -m tests.preview`、`python -m tests.distribution --isolated`，Edge 验证模拟场景、交互、重连、二维码、安装包字节和诊断地址。桌面程序由 `scripts/build_desktop.ps1 -Shortcut` 构建。分发执行 `python scripts/publish_apk.py` 和 `python scripts/package.py --desktop`，去掉 --desktop 可打包源码及 APK。

### 旧格式模拟回归

依次使用 `python -m` 运行下列模块，全部通过。压测为合成 RGS2、256×192 深度、100 特征、双视角、无局域网。均衡 / 精细在 60 秒内输入 29.69 / 28.48 FPS，GPU 利用率中位数 8% / 16%，峰值 28% / 18%，进程峰值 212.1 / 288.5 MiB。这些数据只用于兼容性回归，无法推断纯视频性能。

```text
tests.quality v3
tests.quality v3-ultra ultra
tests.dense
tests.dense --preset ultra
tests.live
tests.live --wide
tests.live --full
tests.live --full --preset ultra
tests.rescan --gpu
tests.benchmark 60 --live
tests.benchmark 60 --live --preset ultra
```

---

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
|原生 / Native|153 passed with a fresh x64 DLL from `scripts/build_native.py` (Zig 0.13.0 toolchain).|
|NumPy|131 passed, 22 hardware-specific skips with `RGSCAN_NUMPY=1`.|
|首次部署 / Bootstrap|Fresh virtual environment, dependency check and GPU check passed. An optional pip version lookup had a transient TLS error.|
|解压测试 / Extracted build|30 depth, CUDA policy, native, precision and visibility tests passed. QR and APK checks passed. One browser disconnect produced a Windows asyncio connection-reset warning.|

## 60 秒实时压测 / 60-second live benchmark

合成 RGS2，256×192 深度，100 个特征，5 米半径，两个独立 960×640 JPEG 视角。使用回环网络、原生 DLL 和 OpenGL，未开 AI。安装依赖的后台任务与测试有重叠。GPU 利用率为整卡采样，不能用两次结果判断档位快慢。

Synthetic RGS2, 256×192 depth, 100 features, 5 m radius, two independent 960×640 JPEG viewers. Loopback transport, native fusion and OpenGL, AI disabled. Dependency installation overlapped with these runs. GPU usage is device-wide. The numbers describe these runs only and cannot rank presets.

|Preset|Input FPS|Follow / orbit FPS|ACK P50 / P95 ms|GPU median / peak|Rejected|
|---|---:|---:|---:|---:|---:|
|Balanced|14.94|14.94 / 14.97|56.75 / 129.49|89% / 95%|0|
|Ultra|18.25|18.25 / 18.25|52.26 / 78.56|94% / 98%|0|

## CUDA 与参考路径 / CUDA and reference paths

在隔离 Python 3.12 环境安装 `backend/requirements-gpu.txt` 和 `onnx==1.17.0`。使用已校验的本地 FP32 权重，重新生成 FP16 缓存。未从零验证模型下载。RTX 2080（计算能力 7.5）实测 CUDA 12.8、cuDNN 9.8 和 ONNX Runtime GPU 1.22.0。两种精度均通过 CUDA 执行提供程序和输出有效性检查。

In a fresh Python 3.12 environment, `pip check` passed. The test used a verified local FP32 model and regenerated FP16 weights. An initial model download was not exercised. The RTX 2080 (compute capability 7.5) passed inference checks on CUDA 12.8, cuDNN 9.8 and ONNX Runtime GPU 1.22.0.

|Precision|10-run mean, 294×392 output|Synthetic RGS2 integration|
|---|---:|---|
|FP16|42.99 ms|Balanced and Ultra each passed 12 inferences with both views.|
|FP32|58.39 ms|High passed 12 inferences with both views.|

NumPy Ultra 的合成墙面 P95 误差为 4.74 mm。上述误差仅针对指定合成场景。The NumPy Ultra reference run measured a synthetic wall P95 error of 4.74 mm. These figures do not predict real-world measurement accuracy.
