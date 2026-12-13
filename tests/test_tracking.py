"""Synthetic drift, changing AR world, outliers and occlusion tests."""

import struct
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from backend.demo import packet
from backend.fusion import project
from backend.protocol import ANCHOR, FEATURE, HEADER, decode, quaternion
from backend.tracking import Tracker, optical_check


def pose_y(degrees):
    a = np.deg2rad(degrees) / 2
    return np.array([0, np.sin(a), 0, np.cos(a)], "f")


def fixture(
    n, world_yaw=0, drift_yaw=0, drift=(0, 0, 0), outliers=0, shift=0, world=27
):
    ts = 1000000000 + n * 100000000
    raw = packet(n, True, ts, shift)
    header = list(HEADER.unpack_from(raw))
    header[0] = b"RGS2"
    header[-1] = 3
    camera = np.array([shift, 0, 0], "f")
    anchor_position = np.array([n * 0.078, -n * 0.023, n * 0.067], "f")
    basis = quaternion(pose_y(world_yaw))
    residual = quaternion(pose_y(drift_yaw))
    translation = basis @ (residual @ camera + drift) + anchor_position
    header[17:24] = [*translation, *pose_y(world_yaw + drift_yaw)]
    features = np.zeros(100, dtype=FEATURE)
    features["id"] = np.arange(1, 101)
    rng = np.random.default_rng(123)
    pts = rng.uniform([-1.86, -0.72, -3.6], [1.86, 0.72, -3.6], size=(100, 3)).astype(
        "f"
    )
    # Limit to the visible far wall. The nearer sphere silhouettes are excluded.
    pts[:, 1] = 0.55 + np.linspace(0, 0.85, 100)
    features["xyz"] = (pts @ residual.T + drift) @ basis.T + anchor_position
    features["xyz"][:outliers] += rng.normal(0, 0.35, (outliers, 3))
    features["confidence"] = 0.94
    return (
        HEADER.pack(*header)
        + ANCHOR.pack(world, ts, *anchor_position, *pose_y(world_yaw), 100)
        + raw[124:]
        + features.tobytes()
    )


def test_anchor_follow_and_drift():
    tr = Tracker()
    f0 = tr.align(decode(fixture(0))[1])
    assert tr.metrics()["alignment"] == "anchor"
    f1 = decode(fixture(1, 42, 2, (0.075, -0.018, 0.02), 16))[1]
    assert np.linalg.norm(f1.translation) > 0.075
    f2 = tr.align(f1)
    assert tr.status["matches"] >= 80 and tr.status["alignment"] == "features"
    np.testing.assert_allclose(f2.translation, f0.translation, atol=2e-5)
    np.testing.assert_allclose(f2.rotation, f0.rotation, atol=2e-5)
    np.testing.assert_allclose(project(f2)[:, :3], project(f0)[:, :3], atol=0.0001)
    # Real camera motion must survive, only the drifting world is corrected.
    f3 = tr.align(decode(fixture(2, 63, 2, (0.075, -0.018, 0.02), 12, shift=0.16))[1])
    np.testing.assert_allclose(f3.translation, [0.16, 0, 0], atol=0.0001)
    assert 0 < tr.rig["position"][0] < 0.16
    assert len(tr.rig["trail"]) == 2
    assert np.isclose(tr.rig["grid_y"], -0.64)


def test_reject_incompatible_anchors_and_jumps():
    tr = Tracker()
    tr.align(decode(fixture(0))[1])
    assert tr.align(decode(fixture(1, drift=(0.42, 0, 0)))[1]) is None
    assert tr.metrics()["alignment"] == "hold"
    assert tr.metrics()["rejected"] == 1
    with pytest.raises(ValueError, match="anchor changed"):
        tr.align(decode(fixture(2, world=99))[1])
    assert tr.align(decode(fixture(3))[1]) is not None


def test_v2_checks():
    base = fixture(1)
    for offset, fmt, value in [
        (124, "Q", 0),
        (168, "I", 1025),
        (132, "Q", 3),
        (24, "Q", 1087999999),
        (16, "Q", 1089999999),
        (140, "f", np.nan),
        (-20, "I", 1),
        (-4, "f", 1.1),
    ]:
        bad = bytearray(base)
        struct.pack_into("<" + fmt, bad, offset, value)
        with pytest.raises(ValueError):
            decode(bad)
    with pytest.raises(ValueError):
        decode(base[:-1])


def test_depth_calibration_and_temporal_blend():
    f = decode(fixture(1))[1]
    fixed = replace(f, depth=np.full_like(f.depth, 3500))
    scale, n, _ = optical_check(fixed)
    assert n > 65 and abs(scale - 3.6 / 3.5) < 0.001
    tr = Tracker()
    tr.stabilize(fixed, project(fixed))
    second = replace(fixed, depth=np.full_like(f.depth, 3520))
    p = project(second)
    assert np.isclose(np.median(p[:, 2]), -3.52)
    q = tr.stabilize(second, p)
    assert -3.52 < np.median(q[:, 2]) < -3.50
    conflict = replace(fixed, depth=np.full_like(f.depth, 1200))
    assert tr.align(conflict) is None
    assert tr.status["alignment"] == "hold"


def test_actual_kotlin_fixture_if_built():
    path = Path("builds/android/sample-v2.rgs1")
    if not path.exists():
        pytest.skip("Run Android testDebugUnitTest for Kotlin fixture")
    seq, f = decode(path.read_bytes())
    assert seq == 4 and f.anchor_id == 77 and f.mode == "hybrid"
    assert len(f.features) == 48 and np.count_nonzero(f.confidence == 220) == 1200
    assert f.features["id"][0] == 1001
    np.testing.assert_allclose(f.translation, [0, 0.2, 0.3])
    assert len(project(f)) == 4800
