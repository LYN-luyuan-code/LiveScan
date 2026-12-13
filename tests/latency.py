"""Measure local round trip to two complete JPEGs at low concurrency."""

import asyncio
import json
import time
from pathlib import Path

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from backend.demo import packet
from backend.server import create_app

from .test_system import picture


async def exercise():
    async with TestClient(TestServer(create_app("loopback"))) as c:
        s = await c.ws_connect("/ws/scan?key=loopback")
        await s.receive_json()
        await s.send_json({"type": "start"})
        await s.receive_json()
        views = [await c.ws_connect("/ws/view?key=loopback") for _ in range(2)]
        for ws in views:
            await picture(ws)
        times = []
        for i in range(55):
            d = packet(seq=i, shift=0.005 * (i % 25))
            start = time.perf_counter()
            await s.send_bytes(d)
            assert (await s.receive_json())["seq"] == i
            await asyncio.gather(*(picture(ws) for ws in views))
            times.append((time.perf_counter() - start) * 1000)
        for ws in views + [s]:
            await ws.close()
        stats = {
            "sample": "synthetic, one outstanding, slower of two viewers incl. Pillow decode",
            "n": 50,
            "p50_ms": round(float(np.median(times[5:])), 2),
            "p95_ms": round(float(np.percentile(times[5:], 95)), 2),
        }
        print(stats)
        Path("builds/latency.json").write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    asyncio.run(exercise())
