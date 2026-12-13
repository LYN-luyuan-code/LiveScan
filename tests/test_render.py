"""Synthetic pose and GPU rendering checks. No phone connection."""

import io

import numpy as np
import pytest
from PIL import Image

from backend.demo import packet
from backend.fusion import project
from backend.overlay import follow_camera
from backend.protocol import decode
from backend.render import MAX_PREVIEW, Renderer
from backend.visibility import encode, observe, with_observations

FOLLOW = (0.0, 0.0, 1.4, "follow")
RIG = {
    "position": np.zeros(3, "f"),
    "forward": np.array([0.0, 0.0, -1.0], "f"),
    "trail": np.array([[-0.4, 0, 0.8], [-0.1, 0, 0.3], [0, 0, 0]], "f"),
}


def surfels(xyz, normals):
    data = np.zeros((len(normals), 11), "f")
    data[:, :3] = xyz
    data[:, 3:6] = (1.0, 0.5, 0.1)
    data[:, 6:8] = (0.06, 1)
    data[:, 8:] = normals
    return data


@pytest.mark.parametrize("gpu", [False, True])
def test_two_scanned_sides_and_unknown_normals(gpu):
    r = Renderer(gpu_order=gpu)
    front = (0, 0, 1.4, "orbit", (0, 0, 0, 4.2))
    rear = (180, *front[1:])
    data = surfels((0, 0, 0), [(0, 0, 1), (0, 0, -1), (0, 0, 0), (0, 0, 0.001)])
    data[1, 3:6] = (0.1, 0.5, 1.0)
    data.flags.writeable = False
    blank = r.draw(data[:0], front)
    a, b = r.draw(data, front), r.draw(data, rear)
    assert a != b and a != blank and b != blank
    assert a == r.draw(data[:1], front)
    assert b == r.draw(data[1:2], rear)
    assert blank == r.draw(data[1:], front) == r.draw(data[:1], rear)
    assert r.ctx.error == "GL_NO_ERROR"


@pytest.mark.parametrize("gpu", [False, True])
def test_tilted_follow_culls_without_hiding_overlay(gpu):
    r = Renderer(gpu_order=gpu)
    view = (42, 17, 1.4, "follow")
    center, _, _, _, back, *_ = follow_camera(RIG, view, r.size)
    data = surfels(center - back * 1.5, [back, -back, (0, 0, 0)])
    overlay = r.draw(data[:0], view, RIG)
    assert overlay == r.draw(data[1:], view, RIG)
    assert overlay != r.draw(data, view, RIG) == r.draw(data[:1], view, RIG)
    assert r.ctx.error == "GL_NO_ERROR"


@pytest.mark.parametrize("gpu", [False, True])
def test_alpha_fades_at_grazing_angles(gpu):
    r = Renderer(gpu_order=gpu)
    view = (0, 0, 1.4, "orbit", (0, 0, 0, 4.2))

    def red(cosine):
        normal = (np.sqrt(1 - cosine**2), 0, cosine)
        r.draw(surfels((0, 0, 0), [normal]), view)
        return r.fb.read(viewport=(480, 320, 1, 1), components=3, alignment=1)[0]

    background, half, full = red(0), red(0.0875), red(0.175)
    assert background == red(-0.1)
    assert background < red(0.04) < half < red(0.14) < full
    assert abs(half - (background + full) / 2) <= 3
    assert abs(full - red(1)) <= 4
    assert r.ctx.error == "GL_NO_ERROR"


@pytest.mark.parametrize("gpu", [False, True])
def test_observation_coverage_and_no_stale_directions(gpu):
    r = Renderer(gpu_order=gpu)
    front = (0, 0, 1.4, "orbit", (0, 0, 0, 4.2))
    rear = (180, *front[1:])
    blank = r.draw(np.empty((0, 11), "f"), front)
    toward = encode([(0, 0, 1)])
    both = observe(toward, [(0, 0, -1)])
    # Missing/cancelled normals can still be displayed from real observations.
    raw = surfels((0, 0, 0), [(0, 0, 0)])
    raw.flags.writeable = False
    one = with_observations(raw, toward)
    two = with_observations(raw, both)
    assert r.draw(one, front) != blank
    assert r.draw(one, rear) == blank
    assert r.draw(two, front) != blank
    assert r.draw(two, rear) != blank
    # A new legacy snapshot must not inherit the two previous directions.
    assert r.draw(raw, front) == blank
    assert r.draw(raw, rear) == blank
    # Even with a remaining front normal, a second observed side is visible.
    thin = surfels((0, 0, 0), [(0, 0, 1)])
    assert r.draw(thin, rear) == blank
    assert r.draw(with_observations(thin, both), rear) != blank
    assert r.ctx.error == "GL_NO_ERROR"


def test_follow_transform():
    for heading in ([0, 0, -1], [1, 0, 0], [0, 0, 1], [-1, 0, 0]):
        rig = {**RIG, "forward": heading}
        center, distance, right, up, back, focal, marker, _ = follow_camera(
            rig, FOLLOW, (960, 640)
        )
        basis = np.stack((right, up, back))
        np.testing.assert_allclose(basis @ basis.T, np.eye(3), atol=1e-6)
        eye = center + distance * back
        assert eye[1] > rig["position"][1]
        assert np.dot(eye, heading) < 0
        assert np.dot(up, marker - center) * focal / distance < 0
        displacement = np.array([1.2, 0.4, -2.9], "f")
        next_center = follow_camera(
            {**rig, "position": displacement}, FOLLOW, (960, 640)
        )[0]
        np.testing.assert_allclose(next_center - center, displacement, atol=1e-6)


def test_overlay_is_not_geometry():
    r = Renderer()
    data = project(decode(packet(raw=True))[1])
    original = data.copy()
    data.flags.writeable = False
    frame = r.draw(data, FOLLOW, RIG)
    assert Image.open(io.BytesIO(frame)).size == (960, 640)
    assert frame != r.draw(data, (20, 10, 1.4, "follow"), RIG)
    assert frame != r.draw(data, FOLLOW, {**RIG, "trail": []})
    assert frame == r.draw(data, FOLLOW, RIG)
    plain = r.draw(data, FOLLOW[:3])
    assert plain != frame
    assert plain == r.draw(data, (*FOLLOW[:3], "orbit"), RIG)
    assert plain == r.draw(data, FOLLOW, None)
    np.testing.assert_array_equal(original, data)
    # New surfaces behind the device must not force auto-fit or obscure the view.
    wall = data.copy()
    wall[:, 2] = 1.85
    assert frame == r.draw(np.concatenate((data, wall)), FOLLOW, RIG)
    large = np.resize(data, (MAX_PREVIEW, 11))
    assert r.draw(large, (60, 30, 6.0, "follow"), RIG)
    assert r.ctx.error == "GL_NO_ERROR"
