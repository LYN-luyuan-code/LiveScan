"""Offline synthetic RGB-D scan followed by a camera walk in the same map.

Requires ffmpeg on PATH. Uses the production aligner, map and GPU renderer.
The 24 fps output timeline is for playback only, not a performance metric.
"""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from backend.clean import SurfaceFilter
from backend.fusion import Map
from backend.protocol import decode, quaternion
from backend.render import Renderer
from backend.tracking import Tracker
from tests.test_tracking import fixture, pose_y


def main():
    video = Path("builds/Follow-demo.mp4")
    video.parent.mkdir(exist_ok=True)
    renderer = Renderer()
    cloud = Map()
    tracker = Tracker()
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "image2pipe",
        "-framerate",
        "24",
        "-c:v",
        "mjpeg",
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "18",
        "-movflags",
        "+faststart",
        str(video),
    ]
    with (
        subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder,
        ThreadPoolExecutor(1) as worker,
    ):
        surface = worker.submit(SurfaceFilter).result()
        try:
            for i in range(192):
                if i < 80:
                    # First walk sideways, collecting synchronized depth and landmarks.
                    shift = 0.88 * np.sin((i / 79 - 0.5) * np.pi)
                    _, raw = decode(fixture(i, world_yaw=0.22 * i, shift=shift))
                else:
                    # Keep the map, then walk around the scene with tracking only.
                    u = (i - 79) / 112
                    yaw = 19 * np.sin(2 * np.pi * u)
                    x = 0.88 * np.cos(np.pi * u)
                    z = 0.42 * np.sin(np.pi * u)
                    raw = replace(
                        raw,
                        translation=np.array([x, 0, z], "f"),
                        rotation=quaternion(pose_y(yaw)),
                        mode="rgb",
                        confidence=None,
                        features=None,
                        depth=None,
                        depth_time=0,
                        cloud_time=0,
                    )
                stamp = 1_000_000_000 + int(i * 1e9 / 24)
                frame = tracker.align(
                    replace(
                        raw,
                        time=stamp,
                        rgb_time=stamp,
                        depth_time=stamp if i < 80 else 0,
                        cloud_time=stamp if i < 80 else 0,
                    )
                )
                assert frame is not None
                if i < 80:
                    clean, samples, _ = worker.submit(surface.apply, frame).result()
                    cloud.reconcile(clean)
                    cloud.integrate(samples, eye=clean.translation)
                    preview = cloud.preview()
                    preview.flags.writeable = False
                image = renderer.draw(preview, (0, 0, 1.4, "follow"), tracker.rig)
                encoder.stdin.write(image)
                if i == 97:
                    video.with_name("Follow-turn.jpg").write_bytes(image)
        finally:
            encoder.stdin.close()
            worker.submit(surface.close).result()
    assert encoder.returncode == 0
    print("Synthetic follow preview", len(cloud.data), "points", video)


if __name__ == "__main__":
    main()
