"""Local synthetic scanner + two independent viewers, never connects to a live scan."""

import argparse
import asyncio
import json
import statistics
import subprocess
import time
from pathlib import Path

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from backend.precision import PROFILES
from backend.server import create_app
from tests.test_tracking import fixture


def gpu_stats():
    line = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=memory.used,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        text=True,
    ).splitlines()[0]
    return tuple(map(int, line.split(",")))


async def run(seconds=30, live=False, preset="balanced"):
    samples = [
        fixture(
            i,
            world_yaw=i,
            drift_yaw=i * 0.08,
            drift=(i * 0.003, 0.0, 0.0),
            outliers=10 if i else 0,
            # Sweep far enough to move the back wall corners outside the
            # default 5 m sphere even when no foreground object moves.
            shift=(i - 12) * (0.055 if live else 0.026),
        )
        for i in range(25)
    ]
    samples += samples[-2:0:-1]
    async with TestClient(TestServer(create_app("testing123"))) as c:
        scan = await c.ws_connect("/ws/scan?key=testing123")
        await scan.receive_json()
        await scan.send_json({"type": "start"})
        await scan.receive_json()
        views = [await c.ws_connect("/ws/view?key=testing123") for _ in range(2)]
        await views[0].send_json({"type": "quality", "preset": preset})
        while True:
            message = await views[0].receive(timeout=4)
            if (
                message.type == WSMsgType.TEXT
                and message.json().get("quality") == preset
            ):
                break
        if live:
            await views[0].send_json({"type": "live", "enabled": True})
            while True:
                message = await views[0].receive(timeout=4)
                if message.type == WSMsgType.TEXT and message.json().get("live_mode"):
                    break
        sizes = [[], []]
        rss = []
        status = {}

        async def read(i):
            async for msg in views[i]:
                if msg.type == WSMsgType.BINARY:
                    sizes[i].append(len(msg.data))
                elif msg.type == WSMsgType.TEXT:
                    rss.append(msg.json()["rss_mb"])
                    status.update(msg.json())

        readers = [asyncio.create_task(read(i)) for i in range(2)]
        await views[1].send_json(
            {"type": "view", "yaw": 24, "pitch": 10, "zoom": 1.25, "camera": "orbit"}
        )
        rtt = []
        proc = []
        readings = []

        async def measure():
            while True:
                readings.append(await asyncio.to_thread(gpu_stats))
                await asyncio.sleep(1)

        sampler = asyncio.create_task(measure())
        start = time.perf_counter()
        scheduled = start
        period = 1 / (30 if live else 15)
        while time.perf_counter() - start < seconds:
            i = len(rtt)
            p = samples[i % len(samples)]
            t = time.perf_counter_ns().to_bytes(8, "little")
            data = p[:4] + i.to_bytes(4, "little") + t * 3 + p[32:132] + t + p[140:]
            a = time.perf_counter()
            await scan.send_bytes(data)
            ack = await scan.receive_json(timeout=5)
            assert ack.get("seq") == i, ack
            rtt.append(round(1000 * (time.perf_counter() - a), 2))
            proc.append(ack["process_ms"])
            now = time.perf_counter()
            scheduled = max(scheduled + period, now)
            await asyncio.sleep(scheduled - now)
        elapsed = time.perf_counter() - start
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)
        for ws in views + [scan]:
            await ws.close()
        await asyncio.gather(*readers)
        assert status["quality"] == preset
        if live:
            assert (
                status["live_mode"]
                and status["capacity"] == PROFILES[preset].live_capacity
            )
            assert 0 < status["live_reach_m"] <= status["live_radius_m"] == 5
            assert status["expired"] and ack["points"] <= status["capacity"]
            assert all(sizes) and not ack["rejected"]
        result = {
            "dataset": "synthetic RGS2 256x192, 100 features, follow and orbit, LAN excluded",
            "live_mode": live,
            "quality": preset,
            "live_radius_m": status["live_radius_m"],
            "live_reach_m": status["live_reach_m"],
            "expired_at_last_status": status["expired"],
            "first_60_p50_ms": statistics.median(proc[:60]),
            "last_60_p50_ms": statistics.median(proc[-60:]),
            "integrated": ack["integrated"],
            "rejected": ack["rejected"],
            "seconds": round(elapsed, 2),
            "sent": len(rtt),
            "input_fps": round(len(rtt) / elapsed, 2),
            "points": ack["points"],
            "ack_p50_ms": statistics.median(rtt),
            "ack_p95_ms": sorted(rtt)[int(0.95 * len(rtt))],
            "processing_p50_ms": statistics.median(proc),
            "render_fps": [round(len(s) / elapsed, 2) for s in sizes],
            "downlink_mbps": [round(sum(s) * 8 / elapsed / 1e6, 2) for s in sizes],
            "total_gpu_used_mib": max(r[0] for r in readings),
            "gpu_usage_percent_p50": statistics.median(r[1] for r in readings),
            "gpu_usage_percent_peak": max(r[1] for r in readings),
            "rss_peak_mib": max(rss),
            "rss_end_mib": rss[-1],
        }
        print(json.dumps(result, indent=2))
        path = "builds/benchmark-live.json" if live else "builds/benchmark.json"
        if preset != "balanced":
            path = path.replace(".json", "-" + preset + ".json")
        Path(path).write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("seconds", type=int, nargs="?", default=30)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--preset", choices=PROFILES, default="balanced")
    args = parser.parse_args()
    asyncio.run(run(args.seconds, args.live, args.preset))
