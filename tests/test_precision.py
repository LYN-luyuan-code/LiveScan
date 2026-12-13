"""Reconstruction modes. Only isolated studios and synthetic observations."""

import asyncio

import numpy as np
import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from backend.clean import SurfaceFilter
from backend.fusion import Map
from backend.precision import PROFILES
from backend.server import Studio, create_app
from tests.test_filter import plane
from tests.test_tracking import fixture


def test_presets_dont_touch_existing_map():
    async def run():
        s = Studio("testing123")

        def change(preset):
            return s.set_quality({"type": "quality", "preset": preset})

        try:
            assert s.info()["quality_controls"] == 1
            assert s.info()["quality"] == s.info()["next_quality"] == "balanced"
            for bad in (False, 1, None, "custom", "", [], {}):
                with pytest.raises(ValueError):
                    await change(bad)
            with pytest.raises(ValueError):
                await s.set_quality(
                    {"type": "quality", "preset": "high", "clear": True}
                )
            s.source = "loading"
            with pytest.raises(ValueError):
                await change("high")
            s.source = "phone"
            s.state = "scanning"
            for quality, voxel in (
                ("fast", 12),
                ("balanced", 8),
                ("ultra", 3),
                ("high", 5),
            ):
                await change(quality)
                assert s.info()["quality"] == s.info()["next_quality"] == quality
                assert s.info()["voxel_mm"] == voxel
            for i in range(6):
                await s.accept(fixture(i, shift=i * 0.02), 0)
            assert s.points and s.tracker.anchor == 27
            s.region = (0.0, 0.0, -6.0, 0.25)
            s.points = 0
            original = s.cloud.data.copy()
            before = s.cloud.observed.copy()
            await change("ultra")
            assert s.info()["next_quality"] == "ultra"
            assert s.info()["quality"] == "high" and s.info()["voxel_mm"] == 5
            assert s.state == "scanning" and s.region and s.tracker.anchor == 27
            np.testing.assert_array_equal(s.cloud.data, original)
            np.testing.assert_array_equal(s.cloud.observed, before)
            await change("high")
            assert s.info()["next_quality"] == "high"
            await change("ultra")
            await s.set_live({"type": "live", "enabled": True})
            assert s.info()["quality"] == "ultra" and s.info()["voxel_mm"] == 3
            assert s.live_mode and s.info()["capacity"] == 400000
            for i in range(6, 13):
                await s.accept(fixture(i, shift=i * 0.02), 0)
            assert s.points
            saved = s.cloud.data.copy()
            await change("fast")
            await s.set_live({"type": "live", "enabled": False})
            np.testing.assert_array_equal(s.cloud.data, saved)
            assert s.info()["quality"] == "ultra" and s.info()["voxel_mm"] == 3
            assert s.info()["next_quality"] == "fast"
            s.reset()
            assert not s.points and s.info()["quality"] == "fast"
            assert s.info()["voxel_mm"] == 12
        finally:
            await s.close()

    asyncio.run(run())


@pytest.fixture(params=[False, True], ids=["cpu", "compute"])
def surface(request):
    filt = SurfaceFilter(gpu=request.param)
    try:
        if request.param and not filt.ctx:
            pytest.skip("Compute unavailable")
        yield filt
        assert bool(filt.ctx) == request.param
    finally:
        filt.close()


def test_camera_motion_and_missing_measurements(surface):
    profile = PROFILES["high"]

    def observe(mm, stamp, eye=0.0, confidence=220):
        f = plane(mm, confidence)
        f.depth_time = stamp
        f.translation[2] = eye
        original = f.depth.copy()
        clean, _, _ = surface.apply(f, profile=profile, spacing=profile.voxel)
        np.testing.assert_array_equal(original, f.depth)
        return clean.depth[16, 32]

    assert observe(2010, 1) == 2010
    # The camera moved 100 mm toward the wall. Reprojection recovers a
    # depth of 1900 mm from independent measurements 10 mm above and below.
    assert observe(1890, 80_000_001, -0.10) == 1900
    assert observe(0, 150_000_001, -0.10) == 0
    assert observe(900, 200_000_001, -0.10) == 0
    assert observe(1890, 1_100_000_001, -0.10) == 1890
    surface.reset()
    assert observe(2010, 1, confidence=96) == 2010
    # AI estimates may never provide evidence for a real surface.
    assert observe(1990, 80_000_001) == 1990
    assert observe(1990, 150_000_001) == 1990


def test_rotated_reprojection_and_changed_calibration(surface):
    p = PROFILES["high"]

    # Sloping plane 0.5 X - Z = 2 m. The same pixel index corresponds to
    # different surfaces after a yaw and an intrinsics change.
    def view(angle, fx, cx, noise_mm, timestamp):
        f = plane(h=64, w=96)
        f.depth_time = timestamp
        f.kd = np.array([fx, fx, cx, 32], "f")
        c, s = np.cos(angle), np.sin(angle)
        f.rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], "f")
        rays = (np.arange(96) - cx) / fx
        exact = 2000 / ((s + 0.5 * c) * rays + c - 0.5 * s)
        f.depth[:] = np.rint(exact + noise_mm)
        clean, _, _ = surface.apply(f, profile=p, spacing=p.voxel)
        return clean.depth[32, cx], exact[cx]

    view(0.0, 100, 44, 0, 1)
    measured, exact = view(np.arctan(0.10), 116, 50, 14, 70_000_001)
    assert abs(measured - (exact + 7)) < 2.5


def test_fine_edge_and_near_detail(surface):
    counts = []
    for mode in ("balanced", "high", "ultra"):
        p = PROFILES[mode]
        cloud = Map(voxel=p.voxel, capacity=50_000)
        for tick in range(9):
            f = plane(600, w=200, h=32)
            f.depth[:, 98:100] = 550
            f.depth_time = tick * 50_000_000 + 1
            clean, points, _ = surface.apply(f, spacing=p.voxel, profile=p)
            np.testing.assert_array_equal(
                clean.depth[16, 96:102], [600, 600, 550, 550, 600, 600]
            )
            if mode == "ultra" and tick < 5:
                assert len(points) == 0
            if len(points):
                cloud.integrate(points, eye=f.translation)
        counts.append(len(cloud.data))
        if mode == "ultra":
            assert np.median(cloud.data[:, 6]) < 0.003
            # Both columns of a 5.5 mm wide strip at 55 cm remain distinct.
            strip = cloud.data[cloud.data[:, 2] > -0.57]
            assert len(np.unique(np.round(strip[:, 0], 4))) == 2
    assert counts[2] > counts[1] > counts[0]


def test_precision_budget_and_reuse(surface):
    f = plane(h=360, w=480)
    for mode in ("balanced", "fast", "high", "balanced"):
        p = PROFILES[mode]
        _, points, _ = surface.apply(f, profile=p, spacing=p.voxel)
        assert p.samples * 0.7 <= len(points) <= p.samples
        assert np.isfinite(points).all()


def test_websocket_quality():
    async def run():
        async with TestClient(TestServer(create_app("testing123"))) as c:

            async def read(ws, pred):
                for _ in range(10):
                    msg = await ws.receive(timeout=3)
                    if msg.type == WSMsgType.TEXT and pred(msg.json()):
                        return msg.json()
                raise AssertionError("Expected synchronized status")

            a, b = [await c.ws_connect("/ws/view?key=testing123") for _ in range(2)]
            await a.send_json({"type": "quality", "preset": "HIGH"})
            await read(a, lambda x: x["type"] == "error")
            await a.send_json({"type": "quality", "preset": "ultra"})
            for ws in (a, b):
                s = await read(ws, lambda x: x.get("quality") == "ultra")
                assert s["next_quality"] == "ultra" and s["voxel_mm"] == 3
                await ws.close()

    asyncio.run(run())
