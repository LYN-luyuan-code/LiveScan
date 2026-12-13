"""Synthetic multi-view surfaces and the shared selection contract."""

import asyncio
import os

import numpy as np
import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from backend.clean import SurfaceFilter, selected
from backend.demo import packet
from backend.depth import Depth
from backend.protocol import Frame
from backend.server import create_app
from tests.test_system import picture


def plane(mm=2000, conf=220, h=32, w=64):
    k = np.array([w, w, w // 2, h // 2], "f")
    return Frame(
        1,
        np.full((h, w, 3), [160, 80, 40], dtype=np.uint8),
        np.full((h, w), mm, "<u2"),
        np.full((h, w), conf, "u1"),
        k,
        k,
        np.zeros(3, "f"),
        np.eye(3, dtype="f"),
        "hybrid",
        depth_time=1,
    )


@pytest.fixture(params=[False, True], ids=["cpu", "compute"])
def surface(request):
    if request.param and (
        os.getenv("RGSCAN_NUMPY") == "1" or os.getenv("RGSCAN_CPU_FILTER") == "1"
    ):
        pytest.skip("GPU filter disabled")
    worker = SurfaceFilter(gpu=request.param)
    if request.param and worker.ctx is None:
        pytest.skip("OpenGL compute unavailable")
    try:
        yield worker
        assert bool(worker.ctx) == request.param
    finally:
        worker.close()


def test_spatial_rejection_and_metric_limits(surface):
    f = plane()
    f.depth[15, 12] = 800
    f.confidence[7, 7] = 35
    f.depth[:, 32:] = 3500
    clean, points, stats = surface.apply(f, far=3.0)
    assert clean.depth[15, 12] == clean.depth[7, 7] == 0
    assert not clean.depth[:, 32:].any()
    assert np.allclose(points[:, 2], -2)
    assert len(points) == f.depth.size // 2 - 2 and stats[
        "filtered"
    ] == f.depth.size - len(points)
    assert np.allclose(points[:, 3:6], np.array([160, 80, 40]) / 255)
    assert not stats["pending"] and not stats["merged"]


def test_temporal_consistency_and_occlusion(surface):
    weak = plane(conf=110)
    _, first, stats = surface.apply(weak)
    assert not len(first) and stats["pending"] > 1000
    _, stable, _ = surface.apply(weak)
    assert len(stable) > 1000
    _, again, stats = surface.apply(plane(2012, 110))
    np.testing.assert_allclose(again[:, :3], stable[:, :3], atol=2e-6)
    assert stats["merged"] == len(again)
    # Reject a brief foreground change, retain its established background.
    _, hand, stats = surface.apply(plane(850))
    assert not len(hand) and stats["pending"] > 1000
    assert len(surface.apply(weak)[1]) > 1000
    surface.reset()
    assert len(surface.apply(plane())[1]) == weak.depth.size
    assert not len(surface.apply(plane(850))[1])
    assert not len(surface.apply(plane(850))[1])
    assert len(surface.apply(plane(850))[1]) == weak.depth.size
    surface.reset()
    _, points, stats = surface.apply(plane(2000, 96))
    assert not len(points) and stats["pending"] > 1000


def test_stationary_large_weak_frame(surface):
    f = plane(conf=110, h=480, w=640)
    assert not len(surface.apply(f)[1])
    samples = surface.apply(f)[1]
    assert 75000 < len(samples) <= 76800
    assert np.isfinite(samples).all()
    if surface.ctx:
        columns = np.rint(samples[:, 0] * 320 + 320).astype(int)
        assert len(np.unique(columns)) == 640


def test_sphere_keeps_all_data_outside_export(surface):
    f = plane()
    region = (0.0, 0.0, -2.0, 0.25)
    _, data, _ = surface.apply(f)
    size, all_inside = selected(data, region)
    sub_count, subset = selected(data, region, 30)
    assert size == sub_count and len(subset) == 30 < size < len(data)
    assert (np.linalg.norm(all_inside[:, :3] - region[:3], axis=1) <= 0.25).all()
    _, inside, _ = surface.apply(f, region=region)
    np.testing.assert_allclose(inside, all_inside, atol=1e-6)
    assert len(surface.apply(f, region=(0.0, 0.0, 0.0, 0.25))[1]) == 0


def test_ai_does_not_run_for_tiny_holes():
    f = plane(h=192, w=256)
    f.depth[30, 30] = 0
    depth = Depth.__new__(Depth)
    depth.infer = lambda _: pytest.fail("unexpected inference")
    assert depth.fill(f)[1] == 0


async def range_session():
    async with TestClient(TestServer(create_app("filtertest"))) as client:
        view = await client.ws_connect("/ws/view?key=filtertest")
        other = await client.ws_connect("/ws/view?key=filtertest")
        scan = await client.ws_connect("/ws/scan?key=filtertest")
        assert (await scan.receive_json())["filter_controls"] == 1

        async def wait_for(channel, condition):
            async with asyncio.timeout(4):
                async for msg in channel:
                    if msg.type == WSMsgType.TEXT and condition(msg.json()):
                        return msg.json()
            raise AssertionError("viewer disconnected")

        async def ply():
            res = await client.get("/api/model.ply?key=filtertest")
            assert res.status == 200
            raw = await res.read()
            return np.frombuffer(raw.split(b"end_header\n")[1], "<f4").reshape(-1, 17)

        for bad in (
            {"radius_m": True},
            {"radius_m": 0.5},
            {"far_m": 4},
            {"far_m": 3, "radius_m": 0},
        ):
            await view.send_json({"type": "filter", **bad})
            await wait_for(view, lambda o: o["type"] == "error")
        await scan.send_json({"type": "start"})
        await scan.receive_json()
        frame = packet(raw=True)
        await scan.send_bytes(frame)
        ack = await scan.receive_json()
        assert ack["points"] > 1000
        full = await ply()
        assert len(full) == ack["points"]
        await picture(view)
        await view.send_json(
            {"type": "view", "camera": "orbit", "yaw": 0, "pitch": 0, "zoom": 1.4}
        )
        await view.send_json({"type": "filter", "radius_m": 1})
        limited = await wait_for(view, lambda o: o.get("radius_m") == 1)
        await wait_for(other, lambda o: o.get("radius_m") == 1)
        subset = await ply()
        assert 0 < len(subset) == limited["points"] < limited["map_points"] == len(full)
        # A second viewer can restore the full map from follow mode.
        await other.send_json({"type": "filter", "radius_m": 0})
        await wait_for(
            other, lambda o: o.get("radius_m") == 0 and o.get("points") == len(full)
        )
        np.testing.assert_array_equal(full, await ply())
        await view.send_json({"type": "filter", "far_m": 1.5})
        await wait_for(view, lambda o: o.get("far_m") == 1.5)
        await scan.send_json({"type": "reset"})
        state = await scan.receive_json()
        assert state["radius_m"] == 0 and state["far_m"] == 1.5 and state["points"] == 0
        await scan.send_json({"type": "start"})
        await scan.receive_json()
        await scan.send_bytes(frame)
        await scan.receive_json()
        state = await (await client.get("/api/status?key=filtertest")).json()
        assert state["points"] < len(full)
        if state["points"]:
            assert (-((await ply())[:, 2])).max() <= 1.501
        await scan.close()
        await view.close()
        await other.close()


def test_filter_api():
    asyncio.run(range_session())
