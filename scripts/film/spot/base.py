"""Time, size and output locations for the 16:9 campaign film."""

from pathlib import Path

import pathcam

ROOT = Path("builds/film/spot").resolve()
WORK = ROOT / "work"
WORK.mkdir(parents=True, exist_ok=True)
RATE = 30
SCAN = 20 * RATE
FILM = 32 * RATE
DELIVERY = (1920, 1080)
LENS = pathcam.LENS
TITLE = "把世界，实时记录成 3D｜实时高斯 2.0"
DEST = ROOT / "把世界，实时记录成 3D - 实时高斯 2.0.mp4"


def sat(x):
    return max(0.0, min(1.0, x))


def step(a, b, t):
    u = sat((t - a) / (b - a))
    return u * u * (3.0 - 2.0 * u)


def ease(a, b, t):
    u = sat((t - a) / (b - a))
    return u * u * u * (10 + u * (6 * u - 15))


def interp(a, b, t):
    return a + (b - a) * t


def lens_pose(i):
    return pathcam.pose(pathcam.FPS * i / RATE)


def ar_pose(i):
    return pathcam.motion(pathcam.FPS * i / RATE)


def stamp(i):
    return 1_000_000_000 + round(1e9 * i / RATE)


def format_num(n):
    return format(int(n), ",d")
