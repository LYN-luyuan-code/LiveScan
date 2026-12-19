"""Compare GPU mirror upload modes on a synthetic large map."""

import time

import moderngl
import numpy as np

from backend.fusion import Map
from backend.surfel_match import SurfelMatcher
from tests.test_surfel_match import fixture


def measure(ctx, cloud, incoming, frame, schedule, incremental):
    matcher = SurfelMatcher(ctx)
    try:
        assert matcher.shader is not None
        times, uploads, matches = [], [], []
        for i, indices in enumerate(schedule):
            samples = cloud.data[indices].copy()
            samples[:, 3] *= 0.997
            cloud.integrate(samples)
            tick = time.perf_counter()
            _, matched = matcher.apply(
                cloud.data,
                incoming,
                frame,
                cloud.voxel,
                cloud=cloud if incremental else None,
            )
            elapsed = 1000 * (time.perf_counter() - tick)
            if i >= 3:
                times.append(elapsed)
                uploads.append(matcher.uploaded_rows)
                matches.append(matched)
        return {
            "p50_p95_ms": np.percentile(times, [50, 95]).round(2).tolist(),
            "uploaded_rows_p50": int(np.median(uploads)),
            "matched_p50": int(np.median(matches)),
        }
    finally:
        matcher.close()


def run():
    ctx = moderngl.create_standalone_context(require=430)
    try:
        frame, plane = fixture()
        xyz = np.indices((120, 100, 120), dtype="f").reshape(3, -1).T
        rows = np.zeros((len(xyz), 11), "f")
        rows[:, :3] = xyz * np.array([0.055, 0.045, -0.055], "f") - [3.3, 2.25, 2.5]
        rows[:, 3:7] = [0.5, 0.5, 0.5, 0.008]
        rows[:, 7] = 4
        rows[:, 10] = 1
        cloud = Map(capacity=1_500_000)
        cloud._batch(np.concatenate((rows, plane)), rebuilding=True)
        incoming = plane.copy()
        incoming[:, 2] -= 0.025
        rng = np.random.default_rng(9)
        schedule = [rng.integers(0, len(cloud.data), size=8000) for _ in range(18)]
        full = measure(ctx, cloud, incoming, frame, schedule, False)
        delta = measure(ctx, cloud, incoming, frame, schedule, True)
        assert full["matched_p50"] == delta["matched_p50"] == len(plane)
        assert delta["uploaded_rows_p50"] < 0.02 * full["uploaded_rows_p50"]
        print({"map_rows": len(cloud.data), "full": full, "incremental": delta})
    finally:
        ctx.release()


if __name__ == "__main__":
    run()
