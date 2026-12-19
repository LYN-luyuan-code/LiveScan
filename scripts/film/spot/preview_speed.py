"""Isolated preview throughput on the film's fixed, synthetic reconstruction."""

import io
import json
from time import perf_counter

import numpy as np
from base import DELIVERY, SCAN, WORK
from model import final_orbit
from PIL import Image
from scan import directory

from backend.render import Renderer
from backend.visibility import with_observations


def benchmark():
    src = directory(False)
    with np.load(src / f"{SCAN - 2:04}.npz") as dataset:
        data = with_observations(dataset["values"], dataset["observed"])
        data.flags.writeable = False
    assert (
        len(data)
        == json.loads((src / "metrics.json").read_text(encoding="utf-8"))[-1]["points"]
    )
    # Replay phone tracking and orbit on the same final map. Unpack all poses before timing.
    cases = {}
    poses = []
    for k in range(60, 540):
        with np.load(src / f"rig{k:04}.npz") as f:
            poses.append(((0, 4, 0.74, "follow"), {key: f[key] for key in f.files}))
    cases["follow"] = poses
    cases["orbit"] = [
        (final_orbit(22 + 4.6 * k / (len(poses) - 1)), None) for k in range(len(poses))
    ]
    renderer = Renderer(*DELIVERY)
    summary = {
        "source": "simulated completed scan, single view, GPU sort, readback and JPEG",
        "size": DELIVERY,
        "points": len(data),
        "renderer": renderer.name,
        "gpu_order": renderer.gpu_order,
        "warmup": 30,
    }
    try:
        for kind, steps in cases.items():
            for view, rig in steps[:30]:
                renderer.draw(data, view, rig)
            times, lengths = [], []
            start = prev = perf_counter()
            for view, rig in steps:
                jpg = renderer.draw(data, view, rig)
                now = perf_counter()
                times.append((now - prev) * 1000)
                prev = now
                lengths.append(len(jpg))
            with Image.open(io.BytesIO(jpg)) as sample:
                sample.load()
                assert sample.size == DELIVERY
            assert len(set(lengths)) > 100 and min(lengths) > 30000
            summary[kind] = {
                "frames": len(steps),
                "fps": round(len(steps) / (prev - start), 2),
                "median_ms": round(float(np.median(times)), 2),
                "p95_ms": round(float(np.percentile(times, 95)), 2),
                "min_jpeg_bytes": min(lengths),
            }
            print(kind, summary[kind], flush=True)
    finally:
        renderer.ctx.release()
    (WORK / "preview-speed.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    benchmark()
