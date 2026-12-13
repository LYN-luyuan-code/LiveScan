"""Offline CUDA and GL integration. Requires the installed depth model and native DLL."""

import argparse
import asyncio

import numpy as np

from backend.depth import Depth
from backend.precision import PROFILES
from backend.protocol import ANCHOR, HEADER
from backend.server import Studio
from tests.test_tracking import fixture


async def run(preset="balanced"):
    engine = Depth()
    infer = engine.infer
    calls = []

    def measured(rgb):
        out = infer(rgb)
        assert np.isfinite(out).all() and np.std(out) > 0
        calls.append(out.shape)
        return out

    engine.infer = measured
    s = Studio("isolated", engine)
    try:
        await s.set_quality({"type": "quality", "preset": preset})
        s.source = "phone"
        last = 0
        delays, filled = [], []
        for i in range(12):
            frame = bytearray(fixture(i, shift=i * 0.005))
            offset = HEADER.size + ANCHOR.size + HEADER.unpack_from(frame)[-4]
            depth = np.frombuffer(frame, "<u2", 256 * 192, offset)
            conf = np.frombuffer(frame, "u1", depth.size, offset + depth.nbytes)
            depth[::10] = 0
            conf[::10] = 0
            last, ack = await s.accept(frame, last)
            delays.append(ack["process_ms"])
            filled.append(s.filled)
            pair = await asyncio.gather(
                s.render((0, 0, 1.4, "follow")), s.render((15, 12, 1.5, "orbit"))
            )
            if i >= PROFILES[preset].warmup:
                assert pair[0] != pair[1]
        current = s.info()
        assert all(
            current[k] for k in ("gpu_filter", "gpu_order", "native_fusion", "ai")
        )
        assert len(calls) == 12 and sum(filled) > 0
        assert (
            current["quality"] == preset
            and current["integrated"] == 12 - PROFILES[preset].warmup
        )
        print(
            "Synthetic RGS2",
            preset,
            engine.provider,
            engine.precision,
            len(calls),
            "inferences,",
            current["points"],
            "points, AI candidates",
            sum(filled),
            "accept p50 ms",
            round(float(np.median(delays)), 2),
        )
    finally:
        await s.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preset", choices=PROFILES, default="balanced")
    asyncio.run(run(parser.parse_args().preset))
