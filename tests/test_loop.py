"""Verify historical map correction, visibility, and retention on a revisit."""

import asyncio
from dataclasses import replace

import numpy as np

from backend.fusion import Map
from backend.live import LiveMap
from backend.loop import LoopCorrection
from backend.protocol import decode
from backend.server import Studio
from backend.visibility import decode as sight_direction
from backend.vision import VisionTracker
from tests.test_surfel_match import fixture
from tests.test_vision import Plane, rgb_packet, texture


def test_verified_revisit_needs_two_consistent_frames():
    tracker = VisionTracker(Plane())
    _, f = decode(rgb_packet(1))
    tracker.align(f)
    anchor = tracker.active
    assert anchor.group == 1
    tracker.group = 6
    rotation = np.eye(3, dtype="f")
    pos = np.zeros(3, "f")
    biased = np.array([0.115, -0.023, 0.020], "f")
    tracker.recent = replace(anchor, group=6, translation=biased)
    tracker.check_loop(anchor, rotation, biased, rotation, pos)
    # A real plan carries both endpoint poses and freezes the first group.
    correction = tracker.loop_candidate
    assert (correction.first, correction.last) == (1, 6)
    np.testing.assert_allclose(correction.transform(6)[1], -biased)
    tracker.loop_candidate = None
    tracker.recent = replace(tracker.recent, gray=np.flipud(anchor.gray).copy())
    tracker.check_loop(anchor, rotation, biased, rotation, pos)
    assert tracker.loop_candidate is None


def test_rekey_old_voxels_preserves_visibility_and_merges_duplicate_layer():
    frame, original = fixture()
    cloud = Map(voxel=0.008, capacity=10000)
    # Distinct samples are 30 mm apart and happen to have different observed
    # directions. The synthetic odometry error moved the second wall 48 mm.
    rows = original[::6].copy()
    rows[:, 2] = -2.004
    rows[:, :2] += 0.002
    cloud.integrate(rows, eye=frame.translation, group=1)
    first_size = len(cloud.data)
    shifted = rows.copy()
    shifted[:, 2] += 0.048
    other_surface = shifted[:10].copy()
    other_surface[:, 0] += 1
    cloud.integrate(np.concatenate((shifted, other_surface)), eye=[0.8, 0, 0], group=6)
    initial = len(cloud.data)
    eye = np.zeros(3, "f")
    correction = LoopCorrection(1, 6, eye, np.array([0, 0, -0.048], "f"), eye)
    assert cloud.realign(correction, max_rows=1) == (0, 0)
    assert len(cloud.data) == initial
    moved, merged = cloud.realign(correction)
    assert moved == initial - first_size
    assert merged == first_size and len(cloud.data) == initial - merged
    assert cloud._size == len(np.unique(cloud.keys))
    local = cloud.data[:, 0] < 0.3
    np.testing.assert_allclose(cloud.data[local, 2], -2.004, atol=1e-6)
    assert np.all(cloud._groups[: cloud._size][local] == 1)
    assert np.all((cloud.observed[local] >> 16) != 0)
    np.testing.assert_array_equal(cloud.preview().observed, cloud.observed)
    np.testing.assert_allclose(
        np.linalg.norm(sight_direction(cloud.observed), axis=1), 1
    )


def test_live_realign_does_not_recreate_evicted_rows():
    _, points = fixture()
    cloud = LiveMap(capacity=10000, radius=2)
    kept = points[::8].copy()
    kept[:, 2] = -1.5
    out = kept.copy()
    out[:, 0] += 6
    eye = np.zeros(3, "f")
    cloud.integrate(kept, eye=eye, group=4)
    n = len(cloud.data)
    cloud.integrate(out, eye=eye, group=5)
    cloud.prune(eye)
    assert cloud.expired > 0 and cloud._size == n
    correction = LoopCorrection(1, 5, eye, np.array([0, 0, -0.04], "f"), eye)
    assert cloud.realign(correction)[0] == n
    assert cloud.expired > 0 and cloud._size <= n
    assert np.min(cloud.data[:, 0]) < 0 and np.max(cloud.data[:, 0]) < 1
    accum = cloud.accumulated()
    assert np.all(accum._groups[: accum._size] == 4)


def test_hold_does_not_apply_an_already_pending_loop():
    async def run():
        studio = Studio("testing123", vision=Plane())
        try:
            image = texture()
            studio.source = "phone"
            for i in range(1, 4):
                await studio.accept(rgb_packet(i, image), 0)
            before = studio.cloud.data.copy()
            eye = np.zeros(3, "f")
            correction = LoopCorrection(0, 1, eye, np.array([0, 0, -0.04], "f"), eye)
            studio.tracker.pending_loop = (studio.tracker.last_time, correction)
            _, hold = await studio.accept(rgb_packet(4, image * 0), 0)
            assert hold["alignment"] == "hold" and hold["loop_moved"] == 0
            np.testing.assert_array_equal(studio.cloud.data, before)
            _, ack = await studio.accept(rgb_packet(5, image), 0)
            assert ack["alignment"] == "vision"
            assert ack["loop_moved"] == 0  # history has to confirm the surface again
            _, ack = await studio.accept(rgb_packet(6, image), 0)
            assert ack["loop_moved"] > 0 and ack["loop_merged"] >= 0
            assert studio.removed == 0
        finally:
            await studio.close()

    asyncio.run(run())
