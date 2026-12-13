"""Camera-centred map and control tests. Synthetic data, no real scanner."""

import asyncio
import os

import numpy as np
import pytest

from backend import live
from backend.live import RADII, LiveMap
from backend.server import Studio
from tests.test_map import grid, wall
from tests.test_tracking import fixture


@pytest.mark.parametrize("gpu", [False, True])
def test_distance_only_rotation_translation_and_promotion(gpu):
    if gpu and os.environ.get("RGSCAN_NUMPY") == "1":
        pytest.skip("CPU reference run")
    m = LiveMap(radius=2, gpu_clean=gpu)
    try:
        m.prepare()
        if gpu and not m.gpu_clean:
            pytest.skip("No GL 4.3")
        p = grid(0, 6)
        p[:, :3] = [
            [0, 0, -2],
            [0, 0, 1],
            [1.6, 0, -1.6],
            [0, 2.1, 0],
            [0, -1.8, 0],
            [1, 0, 0],
        ]
        m.integrate(p, eye=[0, 0, 0])
        f = wall(0)
        f.depth_time = 2_000_000_000
        assert not m.reconcile(f)
        assert len(m.data) == 4 and m.expired == 2
        # Turning around and a long gap must not age out the rest.
        f.rotation = np.diag([-1, 1, -1]).astype("f")
        f.depth_time += 600_000_000_000
        assert not m.reconcile(f)
        assert len(m.data) == 4 and m.expired == 2
        f.translation[0] = 1.5
        assert not m.reconcile(f) and len(m.data) == 4  # duplicate depth
        f.depth_time += 10_000_000
        assert not m.reconcile(f)
        assert len(m.data) == 2 and m.expired == 4
        assert np.all(np.linalg.norm(m.data[:, :3] - f.translation, axis=1) <= 2.0)
        assert m.gpu_clean == gpu
        out = m.accumulated()
        for value in ("data", "keys", "observed"):
            np.testing.assert_array_equal(getattr(m, value), getattr(out, value))
        out.integrate(p)
        assert len(out.data) == 6 and out.capacity == 2_000_000
        assert out.observed[out.data[:, 7] > 1].all()
    finally:
        m.close()


def test_near_and_wide_capacity_with_reobservations_and_duplicates():
    m = LiveMap(capacity=10_000, radius=8)
    p = grid(0, 12000)
    p[:, 0] = (np.arange(12000) % 120 - 60) * 0.012
    p[:, 1] = (np.arange(12000) // 120 - 50) * 0.012
    p[:, 2] = -np.linspace(1.0, 4.0, len(p))
    eye = np.zeros(3, "f")
    m.integrate(p[2000:], eye=eye)
    repeated = np.vstack((p[:2000], p[:2000], p[9000:], p[5000:6000]))
    for _ in range(3):
        m.integrate(repeated, eye=eye)
        assert len(m.data) == 10000 and m.voxel == 0.008
        assert np.count_nonzero(m._table) == len(m.data) and not (m._table < 0).any()
        np.testing.assert_array_equal(
            m._table[m._locate(m.keys)], np.arange(len(m.data)) + 1
        )
        assert m.observed.all()
    assert m.expired == 2000
    distances = np.sort(np.linalg.norm(m.data[:, :3], axis=1))
    all_distances = np.sort(np.linalg.norm(p[:, :3], axis=1))
    np.testing.assert_allclose(distances[:6000], all_distances[:6000], atol=1e-5)
    # The old nearest-only policy kept nothing beyond this boundary.
    assert np.count_nonzero(distances > all_distances[9999]) > 500
    assert m.reach(eye) > 4.0


@pytest.mark.parametrize("gpu", [False, True])
def test_walk_retains_distant_surface_until_radius_shrinks(gpu):
    if gpu and os.environ.get("RGSCAN_NUMPY") == "1":
        pytest.skip("CPU reference run")
    m = LiveMap(capacity=10_000, radius=16, gpu_clean=gpu)
    try:
        m.prepare()
        if gpu and not m.gpu_clean:
            pytest.skip("No GL 4.3")
        # An initial wall 7 m ahead, then a second one after walking back
        # 6 m. Neither capture needs a sensor that can see 13 m.
        sheet = grid(0, 10_000)
        ids = np.arange(len(sheet))
        sheet[:, 0] = ((ids % 100) - 50) * 0.012
        sheet[:, 1] = ((ids // 100) - 50) * 0.012
        sheet[:, 2] = -7
        m.integrate(sheet, eye=[0, 0, 0])
        f = wall(220)
        f.translation[2] = 6
        f.depth_time = 1
        assert m.reconcile(f) == 0
        sheet[:, 2] = 4
        m.integrate(sheet, eye=f.translation)
        far = np.count_nonzero(m.data[:, 2] < 0)
        assert 1800 < far < 2200
        assert len(m.data) == 10000 and 13 <= m.reach(f.translation) < 13.1
        assert m.observed.all()
        prior = m.keys.copy()
        m.integrate(sheet, eye=f.translation)
        np.testing.assert_array_equal(m.keys, prior)
        m.live_radius = 12
        assert m.reconcile(f) == 0 and len(m.data) == 10000
        f.depth_time += 1
        assert m.reconcile(f) == 0
        assert len(m.data) == 10000 - far and m.reach(f.translation) < 2.2
        assert (m.data[:, 2] == 4).all()
        assert m.observed.all() and m.gpu_clean == gpu
        expanded = m.accumulated()
        np.testing.assert_array_equal(expanded.observed, m.observed)
        np.testing.assert_array_equal(expanded.keys, m.keys)
    finally:
        m.close()


def test_live_overflow_native_numpy_parity(monkeypatch):
    rng = np.random.default_rng(408)
    a = grid(0, 15000)
    a[:, :3] = rng.uniform(-5, 5, size=(len(a), 3))
    eye = np.array([0.1, -0.4, 0.2], "f")

    def simulate():
        m = LiveMap(capacity=10000, radius=12)
        m.integrate(a[:9000], eye=eye)
        m.integrate(np.vstack((a[8500:], a[9990:10020], a[5000:5100])), eye=eye)
        assert m.observed.all() and len(m.data) == 10000
        return m.keys.copy(), m.observed.copy(), m.reach(eye)

    native = simulate()
    monkeypatch.setattr(live, "_metrics", None)
    monkeypatch.setattr(live, "_candidates", None)
    monkeypatch.setattr(LiveMap, "_load_kernels", lambda self: None)
    reference = simulate()
    for actual, expected in zip(native, reference):
        np.testing.assert_array_equal(actual, expected)


def test_mixed_masks_and_reinsert():
    m = LiveMap(radius=2)
    f = wall(230)
    p = grid(0, 5)
    p[:, :3] = [[0, 0, -1], [0.05, 0, -1], [0, 0, -2], [0, 0, 3], [0, 0, 5]]
    m.integrate(p[:3])
    for i in (1, 2):
        f.depth_time = i
        m.reconcile(f)
    m.integrate(p[3:])
    f.depth_time = 3
    assert m.reconcile(f) == 2 and m.expired == 2
    assert len(m.data) == 1 and m.data[0, 2] == -2
    m.integrate(p)
    assert len(m.data) == 5


def test_live_switch_and_reset():
    asyncio.run(switch())


async def switch():
    s = Studio("localtest")
    on, off = ({"type": "live", "enabled": b} for b in (True, False))

    def radius(v):
        return s.set_live_radius({"type": "live_radius", "radius_m": v})

    try:
        assert not s.info()["live_mode"] and s.info()["live_controls"] == 1
        assert s.info()["live_radius_controls"] == 1 and s.info()["live_radius_m"] == 5
        assert s.info()["live_radius_options_m"] == [1, 1.5, 2, 3, 5, 8, 12, 16]
        assert s.info()["live_reach_m"] is None
        s.source = "phone"
        s.state = "scanning"
        for i in range(3):
            await s.accept(fixture(i), 0)
        assert s.points
        s.region = (0.0, 0.0, 0.0, 2.0)
        before = s.info()
        for invalid in (1, None, "true", {}):
            with pytest.raises(ValueError):
                await s.set_live({"type": "live", "enabled": invalid})
        with pytest.raises(ValueError):
            await s.set_live({**on, "clear": True})
        for invalid in (0, True, "3", 2.5, 9, None, float("nan"), []):
            with pytest.raises(ValueError):
                await radius(invalid)
        with pytest.raises(ValueError):
            await s.set_live_radius({"type": "live_radius", "radius_m": 1, "extra": 1})
        for value in RADII:
            await radius(value)
            assert s.info()["live_radius_m"] == value
        assert before["points"] == s.points and s.region is not None
        await radius(3)
        await s.set_live(on)
        assert not s.points and not s.stored and s.region is None
        assert s.far == 5 and s.state == "scanning" and s.tracker.anchor == 27
        assert s.info()["capacity"] == 320000
        assert s.info()["live_reach_m"] is None
        for i in range(3, 19):
            await s.accept(fixture(i, shift=(i - 3) * 0.05), 0)
            assert np.all(
                np.linalg.norm(
                    s.cloud.data[:, :3] - s.tracker.previous.translation, axis=1
                )
                < 3.0001
            )
        assert s.points and s.expired and not s.tracker.rejected
        measured = np.linalg.norm(
            s.cloud.data[:, :3] - s.tracker.previous.translation, axis=1
        ).max()
        assert s.info()["live_reach_m"] == pytest.approx(measured, abs=0.001)
        before = s.info()
        await s.set_live(on)
        assert before["revision"] == s.revision and before["points"] == s.points
        with pytest.raises(ValueError, match="anchor changed"):
            await s.accept(fixture(19, world=89), 0)
        s.state = "paused"
        await radius(2)
        assert s.info()["live_reach_m"] == before["live_reach_m"] > 2
        assert before["points"] == s.points
        s.state = "scanning"
        await s.accept(fixture(20, shift=0.75), 0)
        assert 0 < s.points < before["points"] and s.expired > before["expired"]
        assert (
            np.linalg.norm(
                s.cloud.data[:, :3] - s.tracker.previous.translation, axis=1
            ).max()
            <= 2.0001
        )
        assert 0 < s.info()["live_reach_m"] <= 2
        saved = s.stored
        s.state = "paused"
        await s.set_live(off)
        assert s.info()["live_reach_m"] is None
        assert (
            s.state == "paused"
            and s.stored == saved
            and not s.expired
            and not s.removed
        )
        assert s.info()["capacity"] == 2_000_000
        s.state = "scanning"
        await s.accept(fixture(21, shift=0.75), 0)
        assert s.points >= saved
        await s.set_live(on)
        s.reset()
        assert s.info()["live_reach_m"] is None
        assert s.info()["live_mode"] and not s.points and not s.expired
        assert s.state == "idle" and s.cloud.live_radius == 2
        for i in range(3):
            await s.accept(fixture(i), 0)
        saved = s.points
        view = (0.0, 0.0, 1.4, "follow")
        before_hold = s.info()["live_reach_m"]
        jpeg = await s.render(view)
        assert saved
        _, ack = await s.accept(fixture(4, drift=(0.42, 0, 0)), 0)
        assert ack["alignment"] == "hold" and s.points == saved
        assert await s.render(view) is jpeg
        assert s.info()["live_reach_m"] == before_hold
        with pytest.raises(ValueError, match="anchor changed"):
            await s.accept(fixture(13, world=89), 0)
        assert s.points == saved and s.expired == 0
        for i in range(14, 18):
            _, ack = await s.accept(fixture(i, drift=(0.42, 0, 0)), 0)
        assert ack["alignment"] == "anchor" and s.tracker.reacquired
        assert s.tracker.anchor == 27 and s.expired < saved
    finally:
        await s.close()
