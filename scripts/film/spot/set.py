"""Cycles set for the promo. Run from Blender in background mode via launch.py."""

import os
import sys
import time
from pathlib import Path

root = Path.cwd()
sys.path[:0] = [
    str(root / "scripts/film/spot"),
    str(root / "scripts/film/garden"),
    str(root / "scripts/film"),
]
import garden as g
from base import RATE, WORK, lens_pose
from framing import border, plate_size
from garden import Matrix, Vector, b, cam, cd, scene
from landscape import style

folder, width, spp, blur, cinema, frames = sys.argv[sys.argv.index("--") + 1 :]
frames = [int(v) for v in frames.split(",")]
dest = WORK / folder
dest.mkdir(exist_ok=True, parents=True)
style()
cpu_parts = os.getenv("SPOT_CPU_PARTS") == "1"
if folder in ("camera", "check") and not cpu_parts:
    g.bake_geometry(WORK)
width = int(width)
scene.render.resolution_x = width
scene.render.resolution_y = width * (9 if int(cinema) else 12) // 16
scene.cycles.samples = int(spp)
if folder.startswith(("panels", "beauty")):
    scene.cycles.adaptive_min_samples = 4 if not int(cinema) else 6
scene.cycles.seed = 41
if hasattr(scene.cycles, "use_auto_tile") and width <= 3840:
    scene.cycles.use_auto_tile = False
scene.render.fps = RATE
scene.render.use_motion_blur = float(blur) > 0
scene.render.motion_blur_shutter = float(blur)
scene.render.image_settings.compression = 14
cd.sensor_fit = "HORIZONTAL"
cam.rotation_mode = "QUATERNION"
frame_pose = lens_pose
if int(cinema):
    import hero

    frame_pose = hero.pose
    hero.setup(g)
scene.frame_start = 0
scene.frame_end = max(frames) + 2
prev = None
for f in range(min(frames) - 2, max(frames) + 3):
    if int(cinema):
        hero.keyframe(g, f)
    pos, R = frame_pose(f)
    rot = Matrix(R).to_quaternion()
    if prev is not None:
        rot.make_compatible(prev)
    cam.location = Vector(pos)
    cam.rotation_quaternion = rot
    cam.keyframe_insert("location", frame=f)
    cam.keyframe_insert("rotation_quaternion", frame=f)
    prev = rot
for f in frames:
    file = dest / f"{f:04}.png"
    if file.exists():
        continue
    if folder == "panels_hd":
        scene.render.resolution_x, scene.render.resolution_y = plate_size(f)
    if folder.startswith("panels"):
        a, bottom, c, d = border(f)
        scene.render.use_border = True
        scene.render.use_crop_to_border = False
        scene.render.border_min_x, scene.render.border_min_y = 0.0, 0.0
        scene.render.border_max_x, scene.render.border_max_y = c, d
        scene.render.border_min_x, scene.render.border_min_y = a, bottom
    scene.frame_set(f)
    scene.render.filepath = str(file) + (".cpu.part.png" if cpu_parts else ".part.png")
    b.ops.render.render(write_still=True)
    if cpu_parts and file.exists():
        continue
    os.replace(scene.render.filepath, file)
    print("Spot", f, time.ctime(), flush=True)
