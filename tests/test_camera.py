"""A map is shared. Its selection, pan, zoom and orientation are per viewer."""

import asyncio

import numpy as np
import pytest

from backend.camera import Camera
from backend.overlay import follow_camera
from tests.test_map import grid


def test_follow_in_device_frame():
    # When the phone moves and rotates, the device stays pinned to the same
    # screen position while the projected coordinates of a world point change.
    screen = []
    phone = []
    for pos, heading in (
        ([0, 0, 0], [0, 0, -1]),
        ([0.3, 0, -0.4], [0, 0, -1]),
        ([0.3, 0, -0.4], [1, 0, 0]),
    ):
        rig = {"position": pos, "forward": heading}
        c, d, r, u, b, f, marker, _ = follow_camera(
            rig, (0, 0, 1.4, "follow"), (960, 640)
        )

        for points, position in ((phone, marker), (screen, np.array([0, 0, -1.0]))):
            diff = position - c
            points.append(f * np.array([diff @ r, -diff @ u]) / (d - diff @ b))
    np.testing.assert_allclose(phone, [phone[0]] * 3, atol=0.001)
    assert screen[1][0] < screen[0][0] and screen[2][0] < screen[1][0]
    assert abs(screen[0][1] - screen[1][1]) > 1


def test_drag_stays_relative_while_walking_and_turning():
    view = (-30, 60, 1.8, "follow")
    markers = []
    for turn, position, forward in (
        (0, [0, 0, 0], [0, 0, -1]),
        (0, [1, 0, 0], [0, 0, -1]),
        (90, [1, 0, -1], [-1, 0, 0]),
    ):
        rig = {"position": position, "forward": forward}
        c, d, r, u, b, f, m, _ = follow_camera(rig, view, (960, 640))
        np.testing.assert_allclose(m, np.array(position) - [0, 0.64, 0], atol=1e-6)
        markers.append(f * np.array([(m - c) @ r, -(m - c) @ u]) / d)
        assert np.degrees(np.arctan2(b[0], b[2])) == pytest.approx(turn - 30)
        assert np.degrees(np.arcsin(b[1])) == pytest.approx(76)
    np.testing.assert_allclose(markers, [markers[0]] * 3, atol=0.001)


def test_pivot_is_local_and_stable():
    async def run():
        a, b = Camera(), Camera()
        original = grid(0, 20000)
        data = original.copy()
        a.view(1, data)
        base = {"type": "view", "camera": "orbit", "yaw": 0, "pitch": 0, "zoom": 1.4}
        await a.change(base, 1, data)
        await b.change(base, 1, data)
        start = a.view(1, data)
        assert start == b.view(1, data)
        growing = data.copy()
        growing[::2, 0] += 10
        assert start == a.view(1, growing)
        await a.change({**base, "pan": [0.2, 0.3]}, 1, data)
        panned = a.view(1, data)
        assert panned != start and b.view(1, data) == start
        await a.change({**base, "camera": "follow"}, 1, data)
        await a.change({**base, "yaw": 16}, 1, growing)
        assert a.view(1, growing)[4] == panned[4]
        await a.change({**base, "fit": True}, 1, growing)
        assert a.view(1, growing)[4] != start[4]
        assert a.view(2, data) == start
        for bad in [
            {"focus": [-1, 0.2]},
            {"focus": [1.2, 0.3]},
            {"cursor": ["0", 1]},
            {"pan": [10, 0]},
            {"pan": [0, np.nan]},
            {"fit": "true"},
        ]:
            with pytest.raises(ValueError):
                await a.change({**base, **bad}, 2, data)
            assert a.view(2, data) == start
        np.testing.assert_array_equal(data, original)

    asyncio.run(run())
