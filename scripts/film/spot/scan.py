"""In-process RGB-D simulation. Synthetic scratch frames only. No scan server."""

import argparse
import json
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pathcam
from base import RATE, SCAN, WORK, ar_pose, stamp
from PIL import Image
from reconstruct import intrinsics, sensor

from backend.clean import SurfaceFilter
from backend.export import to_ply
from backend.fusion import Map
from backend.precision import PROFILES
from backend.protocol import Frame
from backend.tracking import Tracker

PROFILE = PROFILES["fast"]


def rgbpath(i, draft):
    if draft:
        j = max(0, min(479, round(i * pathcam.FPS / RATE)))
        return pathcam.WORK / "camera" / f"{j:04}.png"
    f = WORK / "camera" / f"{i:04}.png"
    # The dedicated colour pass covers the entire 4:3 sensor even when the
    # optical plate was framed for the split screen. Intrinsics follow its size.
    if f.is_file():
        return f
    wide = WORK / "sensor" / f"{i:04}.png"
    return wide if wide.is_file() else WORK / "sensor_hd" / f"{i:04}.png"


def directory(draft):
    return WORK / ("rough_data" if draft else "data")


def colours(draft):
    # PNGs can be decoded independently. Commit in strict capture order.
    def load(i):
        with Image.open(rgbpath(i, draft)) as raw:
            rgb = np.asarray(raw.convert("RGB"))
        return i, rgb

    with ThreadPoolExecutor(max_workers=3) as readers:
        pending = deque()
        for index in range(SCAN):
            pending.append(readers.submit(load, index))
            if len(pending) > 4:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()


def scan(draft=False):
    dest = directory(draft)
    dest.mkdir(exist_ok=True)
    depths = np.load(WORK / "depth.npy", mmap_mode="r")
    assert depths.shape == (SCAN, 144, 192)
    tracker = Tracker()
    flt = SurfaceFilter()
    cloud = Map(voxel=PROFILE.voxel, capacity=PROFILE.capacity, gpu_clean=flt.ctx)
    cloud.prepare()
    report = []
    print(
        "Filter",
        bool(flt.ctx),
        "native",
        bool(cloud._kernels),
        "GPU clean",
        bool(cloud.gpu_clean),
        flush=True,
    )
    start = time.monotonic()
    try:
        for i, rgb in colours(draft):
            h, w = rgb.shape[:2]
            t = stamp(i)
            d = sensor(i, depths[i]) if i % 2 == 0 else None
            frame = Frame(
                t,
                rgb,
                d,
                None,
                intrinsics(w, h),
                intrinsics(192, 144),
                *ar_pose(i),
                "depth" if d is not None else "rgb",
                anchor_id=1,
                depth_time=t if d is not None else 0,
                rgb_time=t,
            )
            m = tracker.align(frame)
            assert m is not None, tracker.status
            added = 0
            if d is not None:
                ticket = cloud.queue_reconcile(m, None, 5.0)
                clean, samples, _stats = flt.apply(m, far=5.0, spacing=cloud.voxel, profile=PROFILE)
                cloud.reconcile(m, None, 5.0, ticket=ticket)
                added = len(samples)
                if added:
                    cloud.integrate(samples, eye=clean.translation)
                    tracker.integrated += 1
                preview = cloud.preview()
                assert len(preview) == len(preview.observed)
                np.savez(dest / f"{i:04}.npz", values=np.asarray(preview), observed=preview.observed)
            else:
                cloud.break_streak()
            rig = tracker.rig
            np.savez(dest / f"rig{i:04}.npz", **rig)
            report.append(
                {
                    "index": i,
                    "accepted": added,
                    "points": len(cloud.data),
                    "preview": len(preview),
                    "spacing_mm": round(cloud.voxel * 1000, 2),
                }
            )
            if not i % 60 or i == SCAN - 1:
                print(i, report[-1]["points"], round(time.monotonic() - start, 1), flush=True)
        assert tracker.integrated == SCAN // 2 and tracker.rejected == 0
        assert len(cloud.data) < 400000
        if not draft:
            blob = to_ply(cloud.data)
            (WORK / "Courtyard.ply").write_bytes(blob)
            print("PLY", len(blob))
        (dest / "metrics.json").write_text(json.dumps(report), encoding="utf-8")
        print("integrated", tracker.integrated, "rejected", tracker.rejected)
    finally:
        cloud.close()
        flt.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft", action="store_true")
    scan(ap.parse_args().draft)
