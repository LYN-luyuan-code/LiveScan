import numpy as np
import pytest

from backend.orbit import adjust, fit
from backend.overlay import unit_basis
from backend.visibility import encode, observe, with_observations

POSE = (0.0, 0.0, 1.4)
PIVOT = (0.0, 0.0, 0.0, 4.2)


def points(coords, sigma=0.012, normal=(0, 0, 1)):
    data = np.zeros((len(coords), 11), "f")
    data[:, :3] = coords
    data[:, 6] = sigma
    data[:, 7] = 1.0
    data[:, 8:11] = normal
    data.flags.writeable = False
    return data


def project(xyz, pivot, pose):
    right, up, back = unit_basis(*np.radians(pose[:2]))
    delta = xyz - np.array(pivot[:3])
    depth = pivot[3] / pose[2] - delta @ back
    return 0.5 + np.stack((delta @ right, -delta @ up), axis=-1) * [
        0.7,
        1.05,
    ] / np.expand_dims(depth, -1)


def test_initial_fit():
    coords = np.indices((9, 8, 4)).reshape(3, -1).T * 0.2
    data = points(np.vstack((coords, [0.0, 0.0, -120.0])))
    p = fit(data)
    assert p[3] < 6
    uv = project(coords, p, POSE)
    assert np.all((uv > 0.01) & (uv < 0.99))
    assert fit(data[:0]) is None
    assert fit(data[:1])[3] > 0.3


@pytest.mark.parametrize("pose", [(0, 0, 1.4), (51, 63, 0.7), (-80, -34, 4.1)])
def test_zoom_then_drag(pose):
    cursor = np.array([0.69, 0.32])
    pan = np.array([0.03, 0.14])
    right, up, _ = unit_basis(*np.radians(pose[:2]))
    target = (
        ((cursor[0] - 0.5) * right / 0.7 - (cursor[1] - 0.5) * up / 1.05)
        * PIVOT[3]
        / pose[2]
    )
    data = points([target])
    new_pose = (*pose[:2], 2.8)
    p = adjust(data, PIVOT, pose, new_pose, pan=pan, cursor=cursor)
    np.testing.assert_allclose(project(target, p, new_pose), cursor + pan, atol=1e-6)
    assert adjust(data, p, pose, new_pose) == p


def test_front_surface_under_angled_camera():
    pose = (68.0, -32.0, 1.4)
    right, up, back = unit_basis(*np.radians(pose[:2]))
    near = back + 0.3 * right - 0.1 * up
    far = -back + 0.6 * right - 0.2 * up
    data = points([far, near])
    cursor = project(near, PIVOT, pose)
    p = adjust(data, PIVOT, pose, pose, focus=cursor)
    np.testing.assert_allclose(p[:3], near, atol=1e-6)
    np.testing.assert_allclose(
        project(near, p, (110.0, 39.0, 0.5)), [0.5, 0.5], atol=1e-6
    )


def test_blank_and_occluded_picks():
    def pick(data, delta=0.0):
        return adjust(data, PIVOT, POSE, POSE, focus=(0.5 + delta / 960, 0.5))

    cloud = points([[0, 0, -20], [0, 0, 1], [0, 0, 4]])
    assert pick(cloud)[:3] == (0.0, 0.0, 1.0)
    assert pick(cloud[:1]) == PIVOT
    assert pick(cloud[2:]) == PIVOT
    assert pick(cloud, 45) == PIVOT
    assert pick(cloud, 4)[:3] == (0.0, 0.0, 1.0)
    # Farther surface is visible where only the very faint outer halo of the
    # foreground splat overlaps it.
    layered = points([[0, 0, 1], [0.06, 0, -1]])
    assert pick(layered, 10)[2] == -1.0
    # The fragment shader compresses footprints along the surface normal.
    thin = cloud[1:2].copy()
    thin[0, 8:] = (0.96, 0, 0.28)
    assert pick(thin, 4) == PIVOT


def test_pick_each_scanned_side_and_ignore_missing_surface():
    def pick(data, yaw=0):
        pose = (yaw, 0.0, 1.4)
        return adjust(data, PIVOT, pose, pose, focus=(0.5, 0.5))

    # Deliberately put the back-facing point closer to the viewer. It must
    # neither occlude the visible side nor become the new rotation centre.
    both = points([[0, 0, 1], [0, 0, -1]], normal=[(0, 0, -1), (0, 0, 1)])
    assert pick(both)[2] == -1.0
    assert pick(both, 180)[2] == 1.0
    assert pick(both[:1]) == PIVOT
    assert pick(both[1:], 180) == PIVOT
    for normal in [(0, 0, 0), (0, 0, 0.001), (1, 0, 0), (0.9992, 0, 0.04)]:
        assert pick(points([[0, 0, 1]], normal=normal)) == PIVOT
    assert pick(points([[0, 0, 1]], normal=(0.995, 0, 0.10)))[2] == 1.0


def test_pick_off_axis_uses_actual_eye():
    data = points([[-1, 0, 0], [1, 0, 0]], normal=(0.995, 0, 0.1))
    for xyz, expected in zip(data[:, :3], [-1.0, 0.0], strict=True):
        focus = project(xyz, PIVOT, POSE)
        assert adjust(data, PIVOT, POSE, POSE, focus=focus)[0] == expected


def test_pick_filters_observations_with_broad_phase():
    # Rows outside the click footprint must not shift the direction indices.
    rows = points([[5, 0, 0], [0, 0, 1], [-5, 0, 0], [0, 0, -1]], normal=(0, 0, 0))
    codes = encode([(0, 0, 1), (0, 0, -1), (0, 0, -1), (0, 0, 1)])
    data = with_observations(rows, codes)
    reverse = (180, *POSE[1:])
    assert adjust(data, PIVOT, POSE, POSE, focus=(0.5, 0.5))[2] == -1.0
    assert adjust(data, PIVOT, reverse, reverse, focus=(0.5, 0.5))[2] == 1.0
    # A thin voxel observed from both sides stays selectable in either view.
    both = observe(codes[1:2], [(0, 0, 1)])
    thin = with_observations(rows[1:2], both)
    for pose in (POSE, reverse):
        assert adjust(thin, PIVOT, pose, pose, focus=(0.5, 0.5))[2] == 1.0
