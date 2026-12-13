# 把世界，实时记录成 3D

「实时高斯 2.0」的 32 秒、1920 × 1080、30 帧/秒的横屏宣传片。成片、横屏封面和两份平台文案放在 `builds/film/spot/`。该目录属于本地构建输出。中间帧、模拟地图、校验结果和音频保留在独立的 `work/` 下。不会把它们提交到源码库。

## 画面和数据

| 时间 | 画面 | 数据来源 |
| --- | --- | --- |
| 0–3.3 秒 | 从主标题和跟随视角推入庭院 | 在已经生成的模型上回放合成轨迹，按光学深度切回同一机位 |
| 3.3–6 秒 | 从树池退回庭院入口，手机视角移到左边 | 原创海边庭院，Blender 镜头在两个端点匹配手机位姿 |
| 6–13 秒 | 左侧继续走，右侧逐步生成模型，切到自由视角查看 | 同一条采集时间线。右侧只使用当时已经融合的点 |
| 13–16.5 秒 | 长椅和陶盆在手机视角与高斯视角之间对齐 | 按相机内参、位置、偏航、俯仰及滚转配准 |
| 16.5–23 秒 | 跟随方向标转身，补扫拱廊另一侧 | 画面中的点数取自当帧地图。方向标和尾迹只出现在预览 |
| 23–28 秒 | 转到全景，显示 PLY 导出结果，沿同一镜头回到庭院 | 最后一份地图实际导出为 `work/Courtyard.ply`，画面展示预览层 |
| 28–32 秒 | 实景风格镜头穿过标题字形，落到产品名 | 同一三维场景，字形遮罩和本地生成的立体声配乐 |

**模拟**　手机画面、位姿和光学深度来自程序生成的同一个室外空间。20 秒路径长约 15.65 米。RGB 每秒 30 帧，深度图 192 × 144，每秒采用 15 帧，加入可复现的孔洞和测距噪声。走动段从成片第 4 秒开始，镜头进出和片头回放单独处理。素材以离线方式通过项目的 Tracker、SurfaceFilter、Map 和 Renderer。快速档体素边长 12 毫米，单帧距离上限 5 米。体素大小不代表真机测量误差。

**回放**　片头使用上面的模拟地图和轨迹。用户录屏仅供参考构图和视角变化，画面、声音、设备资料和私有扫描数据均未用于作品。片内的特斯拉车机仅是对跟随视角的主观类比，没有使用车标、官方素材或同源技术表述。类比的背景可参看[特斯拉车主手册中的车辆状态显示](https://www.tesla.cn/ownersmanual/model3/zh_cn/GUID-80B80D48-E3A9-4857-864B-F4CC9B56FD7E.html)。

**真机**　本次未连接手机、运行中服务或局域网设备。没有测量真机帧率、延迟、室外采集精度，也没有更新服务。协议、客户端、原生算子和建图逻辑没有改动。宣传画面经过剪辑、调色和排版。

## 复现命令

从项目根目录运行。使用项目 Python 3.12 环境及本地影片依赖 NumPy、Pillow、SciPy、ModernGL、imageio-ffmpeg 和 ffprobe。使用已有的 Blender 4.5.3 引擎及系统字体 Noto Sans SC、Segoe UI、Arial。Blender 以后台离线模式渲染，子进程隐藏窗口。此处仅列相对路径。

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='.;scripts/film/spot;scripts/film/garden;scripts/film;builds/film/spot/work/modules;builds/film/work/local_lib'
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='3'
$env:FILM_DEVICE='OPTIX'
$py='.venv/Scripts/python.exe'
$film='scripts/film/spot'
```

试剪复用了旧庭院模拟的低分辨率彩色帧。第一批相机帧会同时导出场景三角形。低分辨率试剪仅用于检查运镜、转场和字幕，不直接作为成片的画面来源。

```powershell
& $py -u "$film/launch.py" camera 2880 16 282 108 77 394 470 595 160 --blur 0.235
& $py -u "$film/depth.py"
& $py -u "$film/scan.py" --draft
& $py -u "$film/model.py" draft2 1280 --draft
& $py -u "$film/launch.py" lens 1280 10 98:144 818:909 --cinema --blur 0.36
& $py -u "$film/soundtrack.py"
& $py -u "$film/model.py" draft2 1280 61:98 291:329 419:485 591:633 808:841 --draft --redo
& $py -u "$film/cover.py" --draft
& $py -u "$film/finish.py" --draft
& $py -u "$film/audit.py" --draft
```

正式制作可跳过试剪。实拍风格画面和建模都从同一组场景参数、手机位姿与相机标定得出。以下步骤按本次留存帧的范围写出。CPU 从尾部生成完整的传感器视野，GPU 渲染会显示在横屏里的每个区域。为重采样保留至少 30 像素边缘余量。相机内参随图像分辨率更新。

用户最后选定 1080p 后，保留 234 张完整原图以及已经完成的 53 张大尺寸视窗图、53 张建模色彩图。新增的 254 个可见画面使用 1440 × 1080 或 1920 × 1440 画幅，宽幅长椅镜头保留原生 1920 像素宽度。合计 513 个不同的手机画面进入剪辑，其中 12 个机位在开场再次使用。建模另外使用了 313 张 384 × 288 色彩图，采样尺寸为深度图的两倍。传感器专用的小图不充当成片手机视角画面。

命令会复用同批已完成的帧。重新设计镜头或更换尺寸时，请使用新的中间目录。音乐由 `soundtrack.py` 本地合成，包含旋律、鼓组、脚步、鸟声及转场音效。

```powershell
& $py -u "$film/launch.py" camera 2880 16 0:218 247 280 282 300 320 366 394 417 445 470 503 525 577 595 599 --blur 0.235
& $py -u "$film/launch.py" camera 2880 16 598 --blur 0.235 --cpu --threads 10
& $py -u "$film/launch.py" panels_test 2880 16 247 282 394 --blur 0.235 --threads 4
& $py -u "$film/launch.py" panels 2880 16 218:272 --blur 0.235 --threads 4
& $py -u "$film/launch.py" sensor 768 5 599:542:-1 --blur 0.235 --cpu --threads 9
& $py -u "$film/launch.py" panels_hd 1440 10 0:600 --blur 0.235 --threads 4
& $py -u "$film/launch.py" sensor_hd 384 4 599:0:-1 --blur 0.235 --cpu --threads 9
& $py -u "$film/depth.py"
& $py -u "$film/depth.py" --verify
& $py -u "$film/scan.py"
& $py -u "$film/model.py" passes 1920 800
& $py -u "$film/model.py" passes 1920
& $py -u "$film/launch.py" beauty 1920 12 98:144 823:904 --cinema --blur 0.36 --threads 5
& $py -u "$film/soundtrack.py"
& $py -u "$film/cover.py"
& $py -u "$film/finish.py" --part body --workers 3
& $py -u "$film/finish.py" --part tail --workers 3
& $py -u "$film/finish.py" --part join
& $py -u "$film/audit.py"
.venv/Scripts/ruff.exe check scripts/film/spot
& $py -m compileall -q scripts/film/spot
```

## 制作记录

- 恢复渲染时检查了现有 PNG。试剪的 0888 帧含有无效数据，保留中断文件并单独重绘该帧，随后校验了整段。再次光栅化后，600 帧光学深度逐像素相同，共 14,016,574 个有效深度值。
- 首轮试剪发现 24 秒处构图跳变、视频色彩标记不全及个别字幕与浅色地面相叠。将构图过渡提前到同一个环绕镜头内，显式写入 BT.709 标记，并让模型上下缘在文字前淡出。快速推拉时按真实的三维相机位置计算多个曝光采样，保持每次曝光的建图结果不变。
- 复验试剪的全部 960 帧、时间戳、快速起播、色彩标记和声道通过。综合响度 −14.0 LUFS，真峰值 −3.8 dBTP。片尾有意停留在品牌和设备说明上。Ruff 和 Python 编译检查通过。

- 用户将标题调整为「把世界，实时记录成 3D」，主标题用于开场、片名、封面与发布文案，跟随视角类比移到第 17 秒。
- 用户要求全力加速后，将本次影片的后台渲染进程调至普通优先级。原全帧 GPU 和 CPU 任务分别从 `0:600` 与 `598:492:-1` 分头渲染，保留已完成的 234 帧后切换到上列按可见区域分工的命令。两次更改渲染计划时都只结束了本次影片被替换的旧任务。RTX 2080 上该分屏段从每帧约 17 秒降至约 10 秒。Ryzen 5 2600 同期生成全视野传感器彩色帧。以上为本次离线渲染时间。
- 247 和 282 两帧可见区域对照整帧渲染，每通道平均绝对差为 0.51 和 0.37（8 位 RGB）。验算全部成片相机取景范围，都被渲染区域覆盖。98 与 144 两个轨迹接点的旋转矩阵差小于 10⁻¹²。试剪分 27 秒和 5 秒两段编码，拼接时复制视频流，统一加入 32 秒音乐。逐帧检查无时间戳缺口。

- 最终按用户要求以 1080p 交付。切换后的第一批分屏画面约 2.5 秒一帧。检查了 271 到 272 帧的切换及长椅画面的取景连续性。编码时逐张检查可见的四条边，防止裁切漏出黑边。
