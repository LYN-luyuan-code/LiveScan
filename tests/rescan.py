"""Synthetic free-space rescan, no service, input files, phone or network.

Run python -m tests.rescan for the original windowed baseline.
Add --gpu to measure both paths on the same scene and require actual GPU use.
Only reconcile() is timed, including any first-frame synchronization.
"""

import argparse
import json
from time import perf_counter

import numpy as np

from backend.fusion import Map
from tests.test_map import grid, wall

WINDOW = 120_000
CLUSTERS = 15
FRAMES = 12
SIDE = 15
PATCH = SIDE**2
WALL_MM = 3004
INTRINSICS = np.array([215, 214, 127.5, 95.5], "f")
CONTROLS = {
    # Pixel centre and original positive camera depth in metres.
    "occluded": (35, 159, 1.9),
    "occluder": (35, 159, 0.9),
    "missing_depth": (91, 159, 1.9),
    "ai_fill": (146, 159, 1.9),
    "low_confidence": (202, 159, 1.9),
    "outside_fov": (300, 159, 1.9),
}


def patch(u, v, z, tag):
    """A small planar object with spacing greater than one 8 mm voxel."""
    fx, fy, cx, cy = INTRINSICS
    dy, dx = np.indices((SIDE, SIDE), dtype=np.float32).reshape(2, -1)
    rows = grid(0, PATCH)
    rows[:, 0] = (u + 2 * (dx - SIDE // 2) - cx) * z / fx
    rows[:, 1] = (cy - v - 2 * (dy - SIDE // 2)) * z / fy
    rows[:, 2] = -z
    # A lossless synthetic red-channel tag follows each row through swaps.
    rows[:, 3] = tag / 32
    return rows


def seed(cloud):
    eye = np.zeros(3, "f")

    def background(start, count):
        rows = grid(start, count)
        rows[:, 2] = -WALL_MM / 1000
        rows[:, 3] = 0
        cloud.integrate(rows, eye=eye)

    for i in range(CLUSTERS):
        # Place targets in the middle of successive insertion windows.
        # Leave a large trailing wall so swap-deletions never move targets.
        start = i * WINDOW
        background(start, WINDOW // 2)
        points = patch(29 + 48 * (i % 5), 24 + 43 * (i // 5), 1.15 + i * 0.04, i + 1)
        for _ in range(4 if i % 2 else 1):
            cloud.integrate(points, eye=eye)
        if i == 0:
            # The old path also inspects these controls on its first pass.
            for tag, coords in enumerate(CONTROLS.values(), CLUSTERS + 1):
                cloud.integrate(patch(*coords, tag), eye=eye)
        used = len(cloud.data) - start
        assert used == WINDOW // 2 + PATCH * (1 + (len(CONTROLS) if i == 0 else 0))
        background(start + used, WINDOW - used)
        assert len(cloud.data) == start + WINDOW


def room():
    f = wall(confidence=110, width=256, height=192)
    f.mode = "hybrid"
    f.kr = f.kd = INTRINSICS.copy()
    f.depth.fill(WALL_MM)
    # The floating objects are gone. The wall is now visible unless there
    # is a real foreground occluder, a hole or an unreliable measurement.
    f.depth[139:180, 15:56] = 900
    f.depth[139:180, 71:112] = 0
    f.confidence[139:180, 71:112] = 0
    f.confidence[139:180, 126:167] = 96
    f.confidence[139:180, 182:223] = 32
    return f


def count_tags(cloud):
    tags = np.rint(cloud.data[:, 3] * 32).astype(np.int32)
    return np.bincount(tags, minlength=1 + CLUSTERS + len(CONTROLS))


def measure(gpu):
    cloud = Map(gpu_clean=True) if gpu else Map()
    try:
        if not gpu:
            assert cloud.CHECK_LIMIT == WINDOW
        seed(cloud)
        before = count_tags(cloud)
        assert (before[1:] == PATCH).all()
        f = room()
        elapsed, removed = [], []
        for i in range(FRAMES):
            f.time = f.depth_time = f.rgb_time = 2_000_000_000 + i * 66_666_667
            f.translation[0] = 0.002 * np.sin(0.7 * i)
            begin = perf_counter()
            dropped = cloud.reconcile(f)
            elapsed.append(1000 * (perf_counter() - begin))
            removed.append(int(dropped))
            if gpu and not cloud.gpu_clean:
                raise RuntimeError(
                    "GPU cleanup inactive, refusing to report CPU fallback as GPU"
                )
        after = count_tags(cloud)
        residual = after[1 : CLUSTERS + 1]
        retained = dict(zip(CONTROLS, after[CLUSTERS + 1 :].tolist(), strict=True))
        report = {
            "gpu_clean": bool(getattr(cloud, "gpu_clean", False)),
            "native_fusion": cloud._kernels is not None,
            "map_points_before": int(before.sum()),
            "map_points_after": int(after.sum()),
            "floating_before": CLUSTERS * PATCH,
            "floating_after": int(residual.sum()),
            "floating_after_per_window": residual.tolist(),
            "removed_per_frame": removed,
            "cleared_pct": round(
                100 * (1 - float(residual.sum()) / (CLUSTERS * PATCH)), 2
            ),
            "protected_retained": retained,
            "protected_removed": int(sum(PATCH - n for n in retained.values())),
            "wall_removed": int(before[0] - after[0]),
            "first_ms": round(elapsed[0], 2),
            "p50_ms": round(float(np.median(elapsed)), 2),
            "p95_ms": round(float(np.percentile(elapsed, 95)), 2),
            "after_first_p50_ms": round(float(np.median(elapsed[1:])), 2),
            "after_first_p95_ms": round(float(np.percentile(elapsed[1:], 95)), 2),
        }
        assert sum(removed) == before.sum() - after.sum(), report
        assert not any(removed[:2]), report
        assert before[0] == after[0], report
        assert all(v == PATCH for v in retained.values()), report
        if gpu:
            # Require coverage across the entire map, not just the early rows.
            assert report["cleared_pct"] >= 98, report
            assert residual.max() <= PATCH * 0.05, report
        else:
            # Confirm that this fixture still reproduces the old failure.
            assert 0 < report["cleared_pct"] < 50 and residual[-1] == PATCH, report
        return report
    finally:
        if hasattr(cloud, "close"):
            cloud.close()


def run(gpu=False):
    result = {
        "synthetic": True,
        "dataset": "synthetic 256x192 wall rescan, reconcile only, no device or LAN",
        "frames": FRAMES,
        "window_rows": WINDOW,
        "protected_each": PATCH,
        "windowed": measure(False),
    }
    if gpu:
        result["full_map"] = measure(True)
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gpu", action="store_true", help="also require full-map GPU cleanup"
    )
    run(parser.parse_args().gpu)
