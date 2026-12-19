"""Check model coordinates and multiview pose refinement with known geometry."""

import cv2
import numpy as np
import pytest

from backend.learned import MODEL_PATH, LearnedFeatures, learned_matches
from backend.vision import (
    AXES,
    Key,
    camera_pose,
    fit_scale,
    partial_depth,
    refine_coview,
)


@pytest.mark.skipif(
    not MODEL_PATH.is_file(), reason="Optional XFeat weights not downloaded"
)
def test_xfeat_rectangular_image_coordinates():
    model = LearnedFeatures("CPUExecutionProvider")
    rng = np.random.default_rng(123)
    gray = np.zeros((512, 384), "u1") + 40
    for i in range(180):
        x, y = rng.integers([12, 12], [372, 500])
        cv2.circle(
            gray,
            (int(x), int(y)),
            int(rng.integers(3, 14)),
            int(rng.integers(80, 255)),
            -1,
        )
        cv2.putText(
            gray, str(i % 10), (int(x), int(y)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, 180, 1
        )
    shift = np.array([10, -8])
    translated = cv2.warpAffine(
        gray, np.array([[1, 0, shift[0]], [0, 1, shift[1]]], "f"), gray.shape[::-1]
    )
    left, right = model.extract(gray), model.extract(translated)
    a, b = learned_matches(left, right)
    assert len(a) > 100
    np.testing.assert_allclose(np.median(b - a, axis=0), shift, atol=1.0)


def test_coview_pose_refinement_uses_world_coordinates():
    rng = np.random.default_rng(5)
    k = np.array([300, 300, 160, 120], "f")
    identity = np.eye(3, dtype="f")
    xyz = rng.uniform([-0.5, -0.35, 1.5], [0.5, 0.35, 3], (180, 3)).astype("f")
    world = xyz @ AXES
    truth = np.array([0.18, 0.02, 0.04], "f")
    uv = (world - truth) @ AXES
    uv = uv[:, :2] / uv[:, 2:] * k[:2] + k[2:]

    def reference(t):
        return Key(
            np.zeros((240, 320), "u1"),
            k,
            np.ones((240, 320), "f"),
            identity,
            t,
            uv,
            (None, None),
            xyz,
        )

    ref = reference(np.zeros(3, "f"))
    old = reference(np.array([0.08, 0.01, 0], "f"))

    def candidate(key, pos):
        return identity, AXES @ (key.translation - pos), uv, (world - pos) @ AXES

    primary = candidate(ref, truth + np.array([0.012, -0.006, 0.004], "f"))
    second = candidate(old, truth)
    result = refine_coview(ref, primary, old, second, k)
    assert result is not None
    _, position = camera_pose(ref, result)
    np.testing.assert_allclose(position, truth, atol=0.003)


def test_depth_calibration_accepts_a_coherent_scale_change_only():
    y, x = np.mgrid[10:90:5, 10:110:5]
    uv = np.column_stack((x.ravel(), y.ravel())).astype("f")
    depth = 1.15 + np.broadcast_to(np.linspace(0, 0.75, 120, dtype="f"), (100, 120))
    expected = depth[y, x].ravel() * 2.21
    xyz = np.column_stack((uv * 0, expected))
    fit = fit_scale(depth, (None, None, uv, xyz), depth.shape)
    assert fit is not None
    assert fit.scale == pytest.approx(2.21)
    np.testing.assert_allclose(fit.apply(depth[y, x].ravel()), expected, atol=1e-5)
    xyz[::2, 2] *= 0.5
    assert fit_scale(depth, (None, None, uv, xyz), depth.shape) is None


def test_partial_depth_is_limited_to_supported_patches():
    a, b = np.mgrid[28:70:5, 20:49:5]
    c, d = np.mgrid[80:124:5, 89:118:5]
    uv = np.column_stack(
        (np.r_[b.ravel(), d.ravel()], np.r_[a.ravel(), c.ravel()])
    ).astype("f")
    depth = np.full((160, 170), 2, "f")
    wanted = np.r_[np.full(a.size, 1.72), np.full(c.size, 3.10)].astype("f")
    xyz = np.column_stack((uv * 0, wanted))
    aligned, support, _ = partial_depth(depth, (None, None, uv, xyz), depth.shape)
    assert support[45, 35] and support[100, 110]
    assert not support[2, 2] and not support[70, 150]
    assert aligned[45, 35] == pytest.approx(1.72, abs=0.02)
    assert aligned[100, 110] == pytest.approx(3.10, abs=0.02)
