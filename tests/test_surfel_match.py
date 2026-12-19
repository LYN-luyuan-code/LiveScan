"""Repeated estimated surfaces must merge without erasing existing geometry."""

from dataclasses import replace

import numpy as np
import pytest

from backend.fusion import Map
from backend.protocol import decode
from backend.surfel_match import SurfelMatcher
from tests.test_vision import rgb_packet


def fixture():
    _, f = decode(rgb_packet(1))
    frame = replace(
        f,
        depth=np.full(f.rgb.shape[:2], 2000, "u2"),
        kd=f.kr,
        rotation=np.eye(3, dtype="f"),
        translation=np.zeros(3, "f"),
    )
    v, u = np.mgrid[55:85, 97:128]
    points = np.zeros((u.size, 11), "f")
    points[:, 0] = (u.ravel() - frame.kd[2]) * 2 / frame.kd[0]
    points[:, 1] = -(v.ravel() - frame.kd[3]) * 2 / frame.kd[1]
    points[:, 2] = -2
    points[:, 3:6] = [0.42, 0.5, 0.67]
    points[:, 6] = 0.008
    points[:, 7] = 4
    points[:, 10] = 1
    return frame, points


@pytest.mark.parametrize("gpu", [False, True])
def test_repeated_sheet_merge_preserves_separate_surface(gpu):
    ctx = None
    if gpu:
        import os

        if os.getenv("RGSCAN_NUMPY") == "1":
            pytest.skip("CPU reference run")
        import moderngl as gl

        try:
            ctx = gl.create_standalone_context(require=430)
        except gl.Error:
            pytest.skip("No compute context")
    matcher = SurfelMatcher(ctx)
    try:
        if gpu:
            assert matcher.shader is not None
        frame, original = fixture()
        incoming = original.copy()
        incoming[:, 2] -= 0.025
        incoming[:, 7] = 0.5
        distant = incoming.copy()
        distant[:, 2] -= 0.11
        changed_color = incoming.copy()
        changed_color[:, 3:6] = [1.0, 0.0, 0.0]
        opposite = incoming.copy()
        opposite[:, 10] = -1
        before = original.copy()
        merged, count = matcher.apply(original, incoming, frame, 0.008)
        assert count >= 0.90 * len(incoming)
        assert np.count_nonzero(merged[:, 2] == -2) == count
        np.testing.assert_array_equal(original, before)
        for new in (distant, changed_color, opposite):
            output, count = matcher.apply(original, new, frame, 0.008)
            assert count == 0
            np.testing.assert_array_equal(output, new)
        guarded, count = matcher.apply(original, distant, frame, 0.008, guard=True)
        assert not len(guarded) and count == 0
        guarded, count = matcher.apply(original, incoming, frame, 0.008, guard=True)
        assert count >= 0.90 * len(incoming) and len(guarded) >= count
        if gpu:
            assert matcher.shader is not None
        cloud = Map(voxel=0.008, capacity=10000)
        cloud.integrate(original, eye=frame.translation)
        prior = len(cloud.data)
        cloud.integrate(merged, eye=frame.translation)
        assert len(cloud.data) <= prior + 0.1 * len(incoming)
        # A retained old surfel outside the live sphere or region is never revived.
        output, count = matcher.apply(original, incoming, frame, 0.008, live_radius=1.5)
        assert count == 0
        np.testing.assert_array_equal(output, incoming)
    finally:
        matcher.close()
        if ctx:
            ctx.release()


def test_gpu_map_mirror_patches_merged_rows_and_tail_moves():
    import os

    if os.getenv("RGSCAN_NUMPY") == "1":
        pytest.skip("CPU reference run")
    import moderngl as gl

    try:
        ctx = gl.create_standalone_context(require=430)
    except gl.Error:
        pytest.skip("No compute context")
    matcher = SurfelMatcher(ctx)
    try:
        frame, points = fixture()
        cloud = Map(voxel=0.008, capacity=10000)
        for _ in range(3):
            cloud.integrate(points, eye=frame.translation, group=1)
        matcher.apply(cloud.data, points, frame, cloud.voxel, cloud=cloud)
        assert matcher.uploaded_rows == len(cloud.data)
        changed = cloud.data[-9:-5].copy()
        changed[:, 3] *= 0.6
        cloud.integrate(changed, eye=frame.translation, group=2)
        cloud._erase(np.array([7, 79, 99], np.int32))
        matcher.apply(cloud.data, points, frame, cloud.voxel, cloud=cloud)
        assert 5 <= matcher.uploaded_rows <= 7
        actual = np.frombuffer(matcher.buffers[9].read(len(cloud.data) * 44), "f")
        np.testing.assert_array_equal(actual, cloud.data.ravel())
        matcher.apply(cloud.data, points, frame, cloud.voxel, cloud=cloud)
        assert matcher.uploaded_rows == 0
    finally:
        matcher.close()
        ctx.release()
