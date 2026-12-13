"""Synthetic noise, depth drift and moving foreground. No real device or LAN."""

import asyncio
import json
import sys
from pathlib import Path

import numpy as np

from backend.protocol import ANCHOR, HEADER
from backend.server import Studio
from tests.test_tracking import fixture


def noisy(n):
    # Parallel plane at 2m, mild depth drift and a stable 50cm-wide relief.
    base = fixture(n, shift=0.06 * np.sin(n * 0.21))
    header = list(HEADER.unpack_from(base))
    ts = 1_000_000_000 + n * 70_000_000
    header[2:5] = [ts] * 3
    ext = list(ANCHOR.unpack_from(base, 124))
    ext[1], ext[-1] = 0, 0
    rgb = base[172 : 172 + header[-4]]
    rng = np.random.default_rng(n)
    shape = (192, 256)
    v, u = np.indices(shape)
    x = (u - 128) * 1.65 / 215 + 0.06 * np.sin(n * 0.21)
    relief = (abs(x) < 0.25) & (abs(v - 96) < 32)
    d = np.where(relief, 1650.0, 2000.0)
    d += 13 * np.sin(0.76 * n) + rng.normal(0, 7, shape)
    confidence = np.where(rng.random(shape) < 0.17, 220, 110).astype("u1")
    # A hand-shaped block passes through, then leaves the frame.
    if 8 <= n < 30:
        d[30:77, (n - 8) * 6 : 61 + (n - 8) * 6] = 900
    # Isolated unreliable samples and intermittent holes.
    salt = rng.random(shape) < 0.018
    d[salt] = rng.integers(320, 4350, size=salt.sum())
    holes = rng.random(shape) < 0.015
    d[holes] = 0
    confidence[holes] = 0
    return (
        HEADER.pack(*header)
        + ANCHOR.pack(*ext)
        + rgb
        + d.astype("<u2").tobytes()
        + confidence.tobytes()
    )


async def run(label="current", preset="balanced"):
    s = Studio("testing123")
    s.source = "phone"
    await s.set_quality({"type": "quality", "preset": preset})
    t = 0
    times = []
    for n in range(65):
        t, ack = await s.accept(noisy(n), t)
        times.append(ack["process_ms"])
    points = s.cloud.data
    z = -points[:, 2]
    center = z[(np.abs(points[:, 0]) < 0.20) & (np.abs(points[:, 1]) < 0.18)]

    # Quantize xy to cells wider than the sensor pitch and count depth layers.
    def layers(mask):
        p = points[mask, :3]
        ij = np.floor(p[:, :2] / 0.024).astype(int)
        _, idx = np.unique(ij[:, 0] * 10000 + ij[:, 1], return_inverse=True)
        lo = np.full(idx.max() + 1, 1.0e6)
        hi = -lo
        np.minimum.at(lo, idx, p[:, 2])
        np.maximum.at(hi, idx, p[:, 2])
        return len(lo), round(100 * float(np.mean(hi - lo > 0.025)), 2)

    # Fixed ground-truth interior, not enlarged by spurious distant surfaces.
    x, y = points[:, :2].T
    area = (np.abs(x) >= 0.48) & (np.abs(x) < 1.08) & (np.abs(y) < 0.792)
    wall = z[area]
    cells, multi = layers(area)
    covered, _ = layers(area & (np.abs(z - 2) < 0.025))
    relief_cells, _ = layers(
        (np.abs(x) < 0.192) & (np.abs(y) < 0.168) & (np.abs(z - 1.65) < 0.025)
    )
    report = {
        "synthetic": True,
        "preset": s.quality,
        "voxel_mm": s.info()["voxel_mm"],
        "frames": len(times),
        "points": len(z),
        "wall_cells": cells,
        "wall_covered_pct": round(100 * covered / (2 * 25 * 66), 2),
        "relief_covered_pct": round(100 * relief_cells / (16 * 14), 2),
        "wall_multi_pct": multi,
        "wall_p95_mm": round(float(np.percentile(abs(wall - 2), 95) * 1000), 2),
        "off_surface": int((np.minimum(abs(z - 2), abs(z - 1.65)) > 0.065).sum()),
        "floating_near": int((z < 1.25).sum()),
        "center_supported": int((abs(center - 1.65) < 0.04).sum()),
        "p50_ms": round(float(np.median(times)), 2),
        "p95_ms": round(float(np.percentile(times, 95)), 2),
        "removed": s.info().get("removed", 0),
        "gpu": s.info().get("gpu_filter", False),
    }
    print(json.dumps(report))
    Path("builds/quality-" + label + ".json").write_text(json.dumps(report, indent=2))
    if hasattr(s, "close"):
        await s.close()
    else:
        s.gpu.shutdown()
    if label != "baseline":
        assert min(report["wall_covered_pct"], report["relief_covered_pct"]) > 97
        assert multi < 5 and report["off_surface"] < 1500
        assert report["floating_near"] < 1000 and report["removed"] > 500
        if preset in ("high", "ultra"):
            assert report["wall_p95_mm"] < (8.5 if preset == "high" else 6.0)
            assert multi < 1 and report["off_surface"] / len(z) < 0.001
    return report


if __name__ == "__main__":
    asyncio.run(run(*sys.argv[1:]))
