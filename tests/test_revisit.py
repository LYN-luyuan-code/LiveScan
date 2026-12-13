"""Synthetic, stationary rescan regressions. No live service or sensor data."""

import numpy as np
import pytest

from backend.clean import SurfaceFilter
from backend.fusion import Map
from tests.test_map import wall


@pytest.fixture(params=[False, True], ids=["cpu", "compute"])
def surface(request):
    worker = SurfaceFilter(gpu=request.param)
    try:
        if request.param and worker.ctx is None:
            pytest.skip("OpenGL compute unavailable")
        yield worker
        assert bool(worker.ctx) == request.param
    finally:
        worker.close()


def scan(surface, depths, cloud=None):
    frame = wall(confidence=230, width=80, height=60)
    for i, mm in enumerate(depths, start=1):
        frame.depth.fill(mm)
        frame.time = frame.depth_time = i * 50_000_000
        clean, samples, stats = surface.apply(frame)
        if cloud is not None:
            cloud.reconcile(clean)
            cloud.integrate(samples, eye=clean.translation)
        yield samples, stats


def test_one_spike_cannot_restore_erased_anchor(surface):
    cloud = Map(capacity=50_000)
    # The first five observations create a stationary anchor. Replace the
    # foreground, then present one spike within 15 mm of the *erased* surface.
    sequence = [1000] * 5 + [2000] * 9 + [1015] + [2000] * 2
    for i, (samples, stats) in enumerate(scan(surface, sequence, cloud), start=1):
        if i >= 14:
            middle = cloud.data[np.max(np.abs(cloud.data[:, :2]), axis=1) < 0.2]
            assert len(middle) > 80
            np.testing.assert_allclose(middle[:, 2], -2.0, atol=1e-5)
        if i == 15:
            assert not len(samples) and not stats["merged"]
            assert stats["pending"] == 4800
    assert surface.archive.anchors


@pytest.mark.parametrize("old", [1895, 1930])
def test_stale_keyframe_cannot_block_a_persistent_change(surface, old):
    # A 70–105 mm step is within the double-layer rejection band. Once the
    # recent frames all see 2m, the older viewpoint must no longer veto it.
    sequence = [old] * 5 + [2000] * 10
    for i, (samples, stats) in enumerate(scan(surface, sequence), start=1):
        if i in (6, 7):
            assert not len(samples) and stats["pending"] == 4800
        if i >= 8:
            assert len(samples) == 4800
            np.testing.assert_allclose(samples[:, 2], -2.0, atol=1e-5)


def test_alternating_spikes_never_form_a_run(surface):
    # A moving foreground seen every *other* frame is not a consistent run.
    sequence = [2000] * 5 + [1000, 2000] * 6
    for mm, (samples, stats) in zip(sequence, scan(surface, sequence), strict=True):
        if mm == 1000:
            assert not len(samples) and stats["pending"] == 4800
        else:
            assert len(samples) == 4800


def test_pending_depth_bridges_holes_but_not_contradictions(surface):
    weak = wall(confidence=110, width=80, height=60)
    for mm in [2000, 1000, 2000, 1000, 2000, 0]:
        weak.depth.fill(mm)
        weak.time += 50_000_000
        assert not len(surface.apply(weak)[1])
    weak.depth.fill(2000)
    weak.time += 50_000_000
    # Only the four corners lack the four neighbours required for weak depth.
    assert len(surface.apply(weak)[1]) == weak.depth.size - 4


def test_revisit_requires_fresh_measurements_after_gap(surface):
    # Missing depth leaves only an anchor in the same view. A real returning
    # surface should be integrated after confirmation, without a full reset.
    sequence = [1000] * 5 + [0, 0, 1015, 1015]
    *_, first, again = scan(surface, sequence)
    assert not len(first[0]) and first[1]["pending"] == 4800
    assert len(again[0]) == 4800 and again[1]["merged"] == 4800
    np.testing.assert_allclose(again[0][:, 2], -1.0, atol=1e-5)
