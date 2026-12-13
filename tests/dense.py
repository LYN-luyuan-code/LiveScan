"""Reproduce a dense-map scan locally with python -m tests.dense.

One RGS2 acceptance followed by two independent 960x640 JPEG renders per
iteration. Times include the first frame but exclude seed data, generation of
phone fixtures, JPEG verification and any network transport. JSON on stdout.
"""

import argparse
import asyncio
import io
import json
from time import perf_counter

import numpy as np
from PIL import Image

from backend.precision import PROFILES
from backend.server import Studio
from tests.test_map import grid
from tests.test_tracking import fixture

SEED_POINTS = 1_800_000
FRAMES = 100
FOLLOW = (0.0, 0.0, 1.4, "follow")
ORBIT = (24.0, 10.0, 1.25, "orbit", (0.0, 0.0, -3.0, 10.0))


def seed(studio, count=SEED_POINTS):
    # A coloured wall behind the scene at 3.6 m. Its surface cannot hide
    # incoming geometry or be removed as a foreground depth conflict.
    assert studio.viewers == 0
    step = 50_000
    for start in range(0, count, step):
        rows = grid(start, step, step=studio.cloud.voxel)
        rows[:, 2] = -4.204
        rows[:, 3] += (rows[:, 0] + 8) * 0.02
        rows[:, 4] += (rows[:, 1] + 4) * 0.04
        studio.cloud.integrate(rows)
    assert len(studio.cloud.data) == count


def timing(ms):
    p50, p95 = np.percentile(ms, [50, 95])
    return {"p50_ms": round(float(p50), 2), "p95_ms": round(float(p95), 2)}


def verify(jpeg):
    with Image.open(io.BytesIO(jpeg)) as image:
        assert image.format == "JPEG" and image.size == (960, 640)
        image.load()
        # Both views should show scene detail, not just a background.
        low, high = image.getextrema()[1]
        assert high - low > 80


async def run(preset="balanced"):
    # Revisit three camera positions to exercise repeated fusion without
    # triggering a full change in voxel size at the preset's map limit.
    packets = [
        fixture(
            i,
            world_yaw=i * 0.5,
            drift_yaw=0.04 * (i % 18),
            drift=(0.002 * (i % 18), 0, 0),
            outliers=10 if i else 0,
            shift=(0.0, 0.03, 0.06, 0.03)[i % 4],
        )
        for i in range(FRAMES)
    ]
    s = Studio("testing123")
    try:
        profile = PROFILES[preset]
        await s.set_quality({"type": "quality", "preset": preset})
        count = profile.capacity - 200_000
        start = perf_counter()
        seed(s, count)
        s.stored = s.points = count
        s.data = s.cloud.preview()
        s.data.flags.writeable = False
        seed_seconds = perf_counter() - start
        s.source = "phone"
        s.viewers = 2
        last = 0
        accept, render, total, counts = [], [], [], []
        previous = None
        for seq, packet in enumerate(packets):
            start = perf_counter()
            last, ack = await s.accept(packet, last)
            split = perf_counter()
            images = await asyncio.gather(s.render(FOLLOW), s.render(ORBIT))
            end = perf_counter()
            accept.append((split - start) * 1000)
            render.append((end - split) * 1000)
            total.append((end - start) * 1000)
            counts.append(len(s.cloud.data))

            expected = max(0, seq + 1 - profile.warmup)
            assert ack["seq"] == seq and ack["integrated"] == expected, ack
            assert (
                not ack["rejected"]
                and (s.samples > 0) == (expected > 0)
                and s.rig is not None
            )
            assert count <= ack["points"] == counts[-1] <= s.cloud.capacity
            assert len(s.data) == 400_000 and not s.data.flags.writeable
            assert s.cloud.voxel == profile.voxel
            assert images[0] != images[1] and images != previous
            for jpeg in images:
                verify(jpeg)
            previous = images

        assert counts[-1] > count
        assert np.isfinite(s.data).all()
        info = s.info()
        result = {
            "dataset": "synthetic RGS2 256x192, follow + orbit 960x640 JPEG, no LAN",
            "gpu": info["gpu"],
            "gpu_order": info.get("gpu_order", False),
            "gpu_filter": info.get("gpu_filter", False),
            "native_fusion": info["native_fusion"],
            "quality": preset,
            "seed_points": count,
            "seed_seconds_excluded": round(seed_seconds, 3),
            "frames": info["frames"],
            "integrated": info["integrated"],
            "rejected": info["rejected"],
            "map_points_min": min(counts),
            "map_points_max": max(counts),
            "map_points_final": counts[-1],
            "preview_points": info["preview_points"],
            "verified_jpegs": len(total) * 2,
            "accept": timing(accept),
            "two_jpegs": timing(render),
            "combined": timing(total),
        }
        print(json.dumps(result, indent=2))
        return result
    finally:
        if hasattr(s, "close"):
            await s.close()
        else:
            s.gpu.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preset", choices=PROFILES, default="balanced")
    asyncio.run(run(parser.parse_args().preset))
