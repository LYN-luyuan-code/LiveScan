"""Use the Python implementation as a numerical oracle for the Windows CPU kernels."""

from dataclasses import replace

import numpy as np
import pytest

from backend import native
from backend.fusion import project
from backend.protocol import decode
from backend.tracking import Tracker
from tests.test_tracking import fixture


@pytest.mark.skipif(not native._project, reason="optional native kernels")
@pytest.mark.parametrize("limit,raw", [(76800, True), (13007, True), (35003, False)])
def test_native_parity(monkeypatch, limit, raw):
    f = decode(fixture(0, world_yaw=12, drift_yaw=8, drift=(0.2, 0.03, 0.1)))[1]
    rng = np.random.default_rng(45)
    c = rng.integers(90, 256, f.depth.shape, dtype="u1") if raw else None
    f = replace(f, confidence=c, kr=np.array([205.4, 210.3, 129.2, 98.1], "f"))
    d = f.depth.copy()
    d[::24, ::12] = 0
    d[1::7, 1::7] += 48
    d[::5, ::5] += 8
    second = replace(f, depth=d)
    points = project(second, limit=limit, phase=3)
    tracker = Tracker()
    tracker.reference = f
    actual = tracker.stabilize(second, points.copy())
    monkeypatch.setattr(native, "_project", None)
    monkeypatch.setattr(native, "_constrain", None)
    expected = project(second, limit=limit, phase=3)
    np.testing.assert_allclose(points, expected, atol=2e-6)
    tracker.reference = f
    corrected = tracker.stabilize(second, expected.copy())
    np.testing.assert_allclose(actual, corrected, atol=2e-6)
    if raw:
        assert len(actual) < len(points)
