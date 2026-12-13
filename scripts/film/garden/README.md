# 实时高斯 2.0 庭院扫描演示

本次制作使用原创室外场景和模拟传感器。用户录屏仅用于本地观察画面布局和视角变化。成片未使用录屏中的图像、声音、设备信息或地图。界面为演示排版。程序不连接服务，不操作 Android 设备，不读取或更改现有扫描。

竖版上下两幅画面在同一时间轴上。上方为从入口、树池走到长椅、拱廊，再回望庭院的手机视角。下方为项目渲染器实际生成的高斯预览。第 6、10、16 秒切换视角，期间保持融合。横版在自由视角时放大模型。点数取自每帧完整地图，青色轨迹和方向标记仅由跟随视角绘制。

## 2026-12-13 离线模拟制作记录

从仓库根目录执行。以下命令使用 Windows PowerShell。项目虚拟环境用于 GPU 深度和建图，已有的影片制作环境用于调用 Blender、合成和检查。本次在两套环境分别执行，下方以 $filmPy 表示已经装好 NumPy、Pillow 和 imageio-ffmpeg 的影片 Python。沿用 scripts/film/music.py 生成的原声 score.wav。Blender 4.5.3 位于影片工作目录的 engine 下，也可通过 BLENDER_BIN 指定。

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH=(Get-Location).Path+';scripts/film;scripts/film/garden;builds/film/work/local_lib'
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='2'
$env:FILM_DEVICE='OPTIX'
$scanPy='.venv/Scripts/python.exe'
& $filmPy -u scripts/film/garden/render_walk.py camera 1080 12 219 479 130 311 0:480
& $scanPy -u scripts/film/garden/depth_walk.py
& $scanPy -u scripts/film/garden/reconstruct.py --export --wait
& $scanPy -u scripts/film/garden/reconstruct.py --folder wide --width 1620 --free-only --hero
& $filmPy -u scripts/film/garden/cut.py mix
& $filmPy -u scripts/film/garden/cut.py phone
& $filmPy -u scripts/film/garden/cut.py wide
& $filmPy -u scripts/film/garden/cut.py stills
& $filmPy -u scripts/film/garden/verify.py
```

本次合成后用 cut.tag 对两份成片进行无重编码封装，补全 BT.709 色彩声明。脚本已在编码命令中包含该标记。Blender 在后台运行，已有完整帧会跳过。缓存放在 builds/film/garden/work，合成品和模拟 PLY 放在 builds/film/garden，均未提交到仓库。

## 实际结果和验证范围

- 模拟输入为 480 幅 1080 × 810 相机图与同位姿 192 × 144 光轴深度。每秒 24 帧相机图、12 帧深度，模拟路径约 15.64 米。深度由同一场景三角面光栅化，另加小量深度扰动和无效区域。远端截在 5 米。投影和位姿都取自虚拟相机。
- 流畅档初始体素边长 12 毫米。使用现有 Tracker、SurfaceFilter、Map、Renderer 和 to_ply。RTX 2080 的 GPU 滤波、复扫清理、排序与原生融合均启用。两轮重建逐帧统计相同，240 帧深度融合，0 帧位姿拒绝，16,315 个初始高斯点，最终 308,430 个。未观察到的面会保留缺口。
- 两份 H.264 成片均为 20 秒，分别为 1080 × 1920 与 1920 × 1080。全量解码各 480 帧，24 帧每秒，时间戳、亮度变化、快速启动和 BT.709 标记正常。AAC 立体声 48 kHz，综合响度 −14.4 LUFS，真峰值 −1.1 dBTP。已查看两份成片逐秒抽帧和切换前后的关键帧。
- 两幅竖版 PNG 的相机区和模型区与对应渲染帧逐字节一致。单独的 2700 × 1800 全景图来自最后一帧地图的另一个观察角度。PLY 遵循项目现有 17 个浮点字段的格式，已核验点数、长度、有限值和单位四元数。仅含模拟模型，不包含界面和轨迹。
- 回放验证仅针对导出文件。未连接真机，未测网络传输、手机实际深度精度和实时帧率。没有更改应用、原生计算、协议、手势、服务或导出格式。未做第三方 PLY 查看器兼容性测试。
