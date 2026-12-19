"""Camera intrinsics are kept in the graph's resized pixel units."""

import pytest

from backend.metric_depth import focal_scale


def test_metric_focal_scale_at_new_resolution_and_rotation():
    assert focal_scale([800, 820, 319, 239], (480, 640), (448, 336)) == pytest.approx(
        0.567
    )
    assert focal_scale([820, 800, 239, 319], (640, 480), (336, 448)) == pytest.approx(
        0.567
    )
    assert focal_scale([1600, 1640, 319, 239], (480, 640), (448, 336)) == pytest.approx(
        1.134
    )
