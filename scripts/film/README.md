# 实时高斯 2.0 · 把空间带走

这支 32 秒的横版宣传片由离线三维动画、模拟多视角深度重建、中文字幕和原创合成配乐组成。所有场景都在 studio.py 中建模。没有连接扫描服务、读取用户模型或使用真机录像。画面用于解释操作，不能作为设备精度、实测帧率或覆盖率证明。

## 在项目根目录复现

准备 Python 3.12、Blender 4.5.3 和系统字体 Noto Sans SC 可变字体、Arial Bold。制作使用 NumPy 2.3.5、Pillow、SciPy 1.18.1、numba 0.63.1、llvmlite 0.46.0、imageio-ffmpeg 0.8.2。使用独立环境。渲染器读取环境变量 BLENDER_BIN 指定的 Blender 可执行文件，或查找工作目录中 engine 的子目录。默认使用 CPU，可在显卡空闲时设置 FILM_DEVICE 为 OPTIX。

以下命令使用全新的 builds/film/work 目录。已有渲染帧会被跳过，修改镜头后需在新目录单独出帧，并在验收后更新对应镜头。

```powershell
New-Item -ItemType Directory -Force builds/film/work
python scripts/film/music.py
python scripts/film/render.py rgbd 960 9
python scripts/film/cloud.py fuse rgbd
python scripts/film/cloud.py recon 1920 215:840
python scripts/film/render.py master 1920 24 0:252 840:960
python scripts/film/edit.py reels
python scripts/film/edit.py assemble "builds/film/实时高斯 2.0 - 把空间带走.mp4"
python scripts/film/check.py "builds/film/实时高斯 2.0 - 把空间带走.mp4"
```

## 分镜

- 0–6 秒从布料、金属切到全景。用同一把椅子把白色摄影棚和室内空间接在一起。
- 6–12 秒模拟横移采集，彩色画面经过几何表面过渡到三维房间。
- 12–20 秒展示两端独立视角、双击选定中心和环绕观察。
- 20–28 秒用 1 米球形范围保留局部模型，再展示高斯 PLY 导出用途。
- 28–32 秒切回黑色摄影棚，显示名称与采集、重建平台。

帧号从 0 开始，范围的右端不包含在内。转场第 215–251 帧使用两组同步渲染。检查脚本会解码成片，检查帧数、时间戳、异常空帧、重复、立体声音频和网络渐进播放所需的 MP4 索引位置，并在工作目录保存逐秒抽帧图。
