"""CPU and GPU must agree on free space, weak contradictions and row reuse."""

import os

import numpy as np
import pytest

from backend.fusion import Map
from tests.test_map import grid, observe, wall


@pytest.fixture(params=[False, True])
def cloud(request):
    if request.param and os.getenv("RGSCAN_NUMPY") == "1":
        pytest.skip("CPU reference run")
    m = Map(capacity=25000, gpu_clean=request.param)
    try:
        m.prepare()
        if request.param and not m.gpu_clean:
            pytest.skip("No GL 4.3")
        yield m
        if request.param:
            assert m.gpu_clean
    finally:
        m.close()


def test_small_discrepancy_and_evidence_gap(cloud):
    f = wall()
    p = grid(0, 4)
    p[:, :3] = [[0, 0, -1.93], [0, 0.1, -1.93], [0, 0, -1.97], [0, 0, -2.7]]
    for _ in range(3):
        cloud.integrate(p[:1])
    cloud.integrate(p[1:])
    assert not any(observe(cloud, f, 7))
    f.time += 1_000_000_000
    assert observe(cloud, f, 12) == [0] * 7 + [1] + [0] * 3 + [1]
    np.testing.assert_allclose(np.sort(cloud.data[:, 2]), [-2.7, -1.97])


def test_limited_removal_region_and_far(cloud):
    f = wall()
    cloud.REMOVE_LIMIT = 2
    p = grid(0, 12)
    p[:, :3] = np.array(
        [[i * 0.02, 0, -1.0] for i in range(10)] + [[0, 0, -1.7], [0, 0, -2.2]]
    )
    cloud.integrate(p, eye=[0, 0, 0])
    region = (0, 0, -1, 0.09)
    assert sum(observe(cloud, f, 9, region)) == 5
    for _ in range(12):
        f.time += 50_000_000
        assert cloud.reconcile(f, far=1.50) <= 2
    np.testing.assert_allclose(np.sort(cloud.data[:, 2]), [-2.2, -1.7])
    assert cloud.observed.all()
    cloud.integrate(p, eye=[0, 0, 0])
    assert len(cloud.data) == len(p)
    assert sum(observe(cloud, f, 2)) == 0
