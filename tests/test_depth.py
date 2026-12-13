import numpy as np

from backend.demo import packet
from backend.depth import fill_metric
from backend.export import to_ply
from backend.fusion import project
from backend.protocol import decode


def test_metric_guard():
    f = decode(packet(raw=True))[1]
    known = 1000.0 / f.depth
    f.depth = f.depth.copy()
    f.depth[::3, ::3] = 0
    good = f.depth != 0
    result, count = fill_metric(f, known, good, np.ones_like(good))
    assert count > 500 and np.all(result.depth[good] == f.depth[good])
    assert (result.confidence[~good] == 96).sum() == count
    assert fill_metric(f, -known, good, good)[1] == 0
    assert fill_metric(f, np.ones_like(known), good, good)[1] == 0


def test_gaussian_ply():
    pts = project(decode(packet())[1])
    header, payload = to_ply(pts).split(b"end_header\n")
    assert f"element vertex {len(pts)}".encode() in header
    values = np.frombuffer(payload, dtype="<f4").reshape(-1, 17)
    np.testing.assert_allclose(values[:, :3], pts[:, :3])
    np.testing.assert_allclose(np.exp(values[:, 10]), pts[:, 6], rtol=1e-5)
    assert np.isfinite(values).all()


def test_metric_fit_on_noisy_input_matches_original():
    from backend import depth

    f = decode(packet(raw=True))[1]
    noise = np.random.default_rng(912)
    prediction = (
        3.4 * 1000 / f.depth + 0.125 + noise.normal(0, 0.002, f.depth.shape)
    ).astype("f")
    prediction[::9] += 0.43
    f.depth = f.depth.copy()
    f.depth[1::5, ::3] = 0
    valid = f.depth != 0

    def reference(x, y):
        keep = np.ones(len(x), bool)
        for _ in range(3):
            a, b = np.polyfit(x[keep], y[keep], 1)
            keep = np.abs((x * a + b) / y - 1) < 0.12
        return a, b

    result, count = depth.fill_metric(f, prediction, valid, np.ones_like(valid))
    assert count > 100
    a, b = reference(prediction[valid], 1000.0 / f.depth[valid])
    added = (result.depth != 0) & ~valid
    expected = np.rint(1000.0 / (a * prediction[added] + b))
    np.testing.assert_array_equal(result.depth[added], expected)
    np.testing.assert_array_equal(result.depth[valid], f.depth[valid])
