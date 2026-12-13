"""Six synthetic seconds of moving RGS2 input with two independent JPEG views."""

import argparse
import asyncio
import json
import struct
from time import perf_counter

import numpy as np

from backend.precision import PROFILES
from backend.server import Studio
from tests.dense import FOLLOW, ORBIT, timing, verify
from tests.test_map import grid
from tests.test_tracking import fixture


def moving(i):
    packet = bytearray(fixture(i, shift=0.85 * np.sin(i / 23)))
    for offset in (8, 16, 24, 132):
        struct.pack_into("<Q", packet, offset, 1_000_000_000 + i * 1_000_000_000 // 30)
    return packet


async def run(full=False, wide=False, preset="balanced"):
    packets = [moving(i) for i in range(180)]
    s = Studio("isolated")
    try:
        profile = PROFILES[preset]
        await s.set_quality({"type": "quality", "preset": preset})
        s.source = "phone"
        s.state = "scanning"
        if wide:
            await s.set_live_radius({"type": "live_radius", "radius_m": 16})
        await s.set_live({"type": "live", "enabled": True})
        assert s.cloud.capacity == profile.live_capacity
        if full or wide:
            # A close wall previously scanned behind the camera. It shares
            # the budget with both reobserved and new voxels in front.
            ids = np.arange(s.cloud.capacity)
            seed = grid(0, len(ids))
            seed[:, 0] = (ids % 450 - 224.5) * profile.voxel
            seed[:, 1] = (ids // 450 - 199.5) * profile.voxel
            seed[:, 2] = 13 if wide else 1.69
            s.cloud.integrate(seed, eye=[0, 0, 11 if wide else 0])
            assert len(s.cloud.data) == s.cloud.capacity
        last, peak = 0, 0
        inputs, combined = [], []
        for i, packet in enumerate(packets):
            start = perf_counter()
            last, ack = await s.accept(packet, last)
            inputs.append((perf_counter() - start) * 1000)
            images = await asyncio.gather(s.render(FOLLOW), s.render(ORBIT))
            combined.append((perf_counter() - start) * 1000)
            assert ack["seq"] == i and not ack["rejected"]
            assert s.stored <= s.cloud.capacity and s.cloud.voxel == profile.voxel
            assert (
                np.max(
                    np.linalg.norm(
                        s.cloud.data[:, :3] - s.tracker.previous.translation, axis=1
                    ),
                    initial=0,
                )
                <= s.live_radius + 0.0001
            )
            if i > max(2, profile.warmup):
                assert s.stored and images[0] != images[1]
                for image in images:
                    verify(image)
            peak = max(peak, s.stored)
        assert s.expired and ack["integrated"] >= 175
        if full or wide:
            assert peak == s.cloud.capacity
        if wide:
            assert s.live_reach > 13
            assert (s.cloud.data[:, 2] > 12).sum() > 10000
        print(
            json.dumps(
                {
                    "synthetic_frames": len(packets),
                    "quality": preset,
                    "prefilled": full or wide,
                    "radius_m": s.live_radius,
                    "reach_m": s.live_reach,
                    "retained_over_12m": int((s.cloud.data[:, 2] > 12).sum()),
                    "network": False,
                    "gpu": s.info()["gpu"],
                    "gpu_clean": s.cloud.gpu_clean,
                    "peak": peak,
                    "final": s.stored,
                    "expired": s.expired,
                    "integrated": ack["integrated"],
                    "accept": timing(inputs),
                    "combined": timing(combined),
                    "first60": timing(combined[:60]),
                    "last60": timing(combined[-60:]),
                }
            )
        )
    finally:
        await s.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    parser.add_argument(
        "--wide", action="store_true", help="Preload a distant wall, 16 m retention"
    )
    parser.add_argument("--preset", choices=PROFILES, default="balanced")
    args = parser.parse_args()
    asyncio.run(run(args.full, args.wide, args.preset))
