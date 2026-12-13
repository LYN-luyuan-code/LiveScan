"""Synthetic GL regression tests and benchmark: python -m tests.test_gpu_order."""

from time import perf_counter

import moderngl as gl
import numpy as np
import pytest

from backend.render import MAX_PREVIEW, Renderer
from backend.visibility import encode, observe, with_observations

VIEWS = (
    (0, 0, 1.0, "orbit", (0.0, 0.0, 0.0, 4.0)),
    (39, -18, 1.5, "orbit", (0.0, 0.0, 0.0, 4.0)),
)


def _cloud(n):
    rng = np.random.default_rng(183)
    data = rng.random((n, 11), dtype="f")
    data[:, :3] = data[:, :3] * 2 - 1
    data[:, 6:8] = (0.009, 2)
    data[:, 8:] = (0, 0, 1)
    return data


def _renderer():
    r = Renderer()
    if r.ctx.version_code < 430:
        pytest.skip("GL 4.3 required for compute tests")
    assert r.gpu_order
    return r


def _gpu_indices(r):
    # Tests only. The live renderer never reads counts or indices from GL.
    command = np.frombuffer(r.sorter.command.read(), dtype="u4")
    assert tuple(command[1:]) == (1, 0, 0, 0)
    return np.frombuffer(r.order.read(), dtype="u4")[: command[0]]


def test_stable_depth_and_culling():
    r = _renderer()
    data = _cloud(MAX_PREVIEW)
    # Many ties across workgroups. Include near-plane and frustum rejects,
    # the lowest u16 key, and a last partial group at each scan boundary.
    data[::3, 2] = 0.375
    data[::7, 2] = -42
    data[::19, 2] = 3.99
    data[::23, 0] = 120
    data[::29, 1] = -120
    data.flags.writeable = False
    for size in (1, 255, 256, 257, 65535, 65536, 65537, len(data)):
        cloud = data[:size]
        r.draw(cloud, VIEWS[0])
        x, y, z = cloud[:, :3].T
        valid = np.flatnonzero((x < 120) & (y > -120) & (z != 3.99))
        keys = np.clip(z[valid] * 1000 + 32768, 0, 65535).astype("u2")
        want = valid[np.argsort(keys, kind="stable")]
        np.testing.assert_array_equal(_gpu_indices(r), want)
    # Both saturation limits are valid keys, distinct from the cull sentinel.
    far = _cloud(6)
    far[:, 2] = [36.0, -40.0, 0.0, 38.0, -44.0, 66.0]
    r.draw(far, (0, 0, 1.0, "orbit", (0.0, 0.0, 0.0, 64.0)))
    np.testing.assert_array_equal(_gpu_indices(r), [1, 4, 2, 0, 3])
    assert r.ctx.error == "GL_NO_ERROR"


def test_repeat_view_and_blending():
    r = _renderer()
    data = _cloud(32777)
    # All surfels at the same depth, different colours, intersecting footprints.
    data[:, 2] = -0.25
    data.flags.writeable = False
    original = r.draw(data, VIEWS[0])
    assert original != r.draw(data, VIEWS[1])
    assert original == r.draw(data, VIEWS[0])
    r.gpu_order = False
    assert original == r.draw(data, VIEWS[0])
    assert r.ctx.error == "GL_NO_ERROR"


def test_gpu_rejects_unseen_directions_before_sort():
    r = _renderer()
    data = _cloud(8)
    data[:, :3] = 0
    data[:, 8:] = [
        (0, 0, 1),
        (0, 0, -1),
        (0, 0, 0),
        (0, 0, 0.001),
        (1, 0, 0),
        (0.995, 0, 0.1),
        (0.995, 0, 0.1),
        (0.995, 0, -0.1),
    ]
    # Same normal on opposite sides of the screen faces the eye differently.
    data[5:, 0] = [1, -1, -1]
    front = r.draw(data, VIEWS[0])
    np.testing.assert_array_equal(_gpu_indices(r), [0, 6, 7])
    r.gpu_order = False
    assert front == r.draw(data, VIEWS[0])
    assert r.ctx.error == "GL_NO_ERROR"


def test_gpu_observed_culling_and_subsampling():
    r = _renderer()
    data = _cloud(MAX_PREVIEW + 1)
    data[:, :3] = 0
    data[:, 8:] = 0
    data.flags.writeable = False
    codes = np.zeros(len(data), "u4")
    front = encode([(0, 0, 1)])
    rear = encode([(0, 0, -1)])
    codes[1] = front[0]  # discarded by the stride of 2
    codes[2] = front[0]
    codes[4] = rear[0]
    codes[-1] = observe(front, [(0, 0, -1)])[0]
    cloud = with_observations(data, codes)
    r.draw(cloud, VIEWS[0])
    np.testing.assert_array_equal(_gpu_indices(r), [1, MAX_PREVIEW // 2])
    r.draw(cloud, (180, *VIEWS[0][1:]))
    np.testing.assert_array_equal(_gpu_indices(r), [2, MAX_PREVIEW // 2])
    r.draw(data, VIEWS[0])
    assert not len(_gpu_indices(r))
    assert r.ctx.error == "GL_NO_ERROR"


def test_fallback_without_compute(monkeypatch):
    create = gl.create_standalone_context

    def legacy(*, require):
        if require > 330:
            raise gl.Error("Simulated GL 3.3")
        return create(require=require)

    monkeypatch.setattr(gl, "create_standalone_context", legacy)
    r = Renderer()
    assert not r.gpu_order
    assert r.draw(_cloud(500), VIEWS[0]) != r.draw(_cloud(0), VIEWS[0])
    assert r.ctx.error == "GL_NO_ERROR"


def benchmark():
    """Two 960x640 JPEGs per iteration. Excludes capture, fusion and network."""
    r = Renderer()
    if not r.gpu_order:
        raise RuntimeError("GPU ordering unavailable")
    print(r.name, "GL", r.ctx.version_code, "synthetic data")
    for n in (20000, MAX_PREVIEW):
        data = _cloud(n)
        data.flags.writeable = False
        for upload in (False, True):
            # Use a fresh read-only view to trigger one upload per pair,
            # as when a new map revision is rendered on phone and desktop.
            samples = {False: [], True: []}
            for i in range(36):
                for gpu in (bool(i % 2), not i % 2):
                    r.gpu_order = gpu
                    cloud = data.view() if upload else data
                    start = perf_counter()
                    for view in VIEWS:
                        r.draw(cloud, view)
                    samples[gpu].append((perf_counter() - start) * 1000)
            for gpu, times in samples.items():
                p50, p95 = np.percentile(times[6:], (50, 95))
                print(
                    f"{n:6} upload={upload!s:5} GPU={gpu!s:5} "
                    f"two views p50={p50:.2f} ms p95={p95:.2f} ms"
                )
            assert r.ctx.error == "GL_NO_ERROR"


if __name__ == "__main__":
    benchmark()
