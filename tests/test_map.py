import numpy as np
import pytest

from backend import visibility
from backend.export import to_ply
from backend.fusion import Map
from backend.protocol import Frame


def grid(start, n, step=0.008):
    ids = np.arange(start, start + n)
    points = np.zeros((n, 11), "f")
    points[:, 0] = ((ids % 2000) - 1000 + 0.5) * step
    points[:, 1] = ((ids // 2000) - 500 + 0.5) * step
    points[:, 2] = -1.004
    points[:, 3:6] = [0.2, 0.3, 0.6]
    points[:, 6] = 0.006
    points[:, 7] = 1
    points[:, 10] = 1
    return points


def test_map_merges_per_frame_and_preserves_weight():
    m = Map(capacity=10)
    p = grid(23, 1)
    dup = p.copy()
    dup[0, 0] += 0.001
    dup[0, 3] = 1
    dup[0, 7] = 0.5
    dup[0, 10] = 0
    m.integrate(np.vstack([p, dup]))
    assert len(m.data) == 1
    np.testing.assert_allclose(
        m.data[0, [3, 7, 10]], [0.7 / 1.5, 1, 1 / 1.5], rtol=1e-6
    )
    m.integrate(dup)
    np.testing.assert_allclose(
        m.data[0, [3, 7, 10]],
        [(0.7 / 1.5 + 0.5) / 1.5, 1.5, (1 / 1.5) / 1.5],
        rtol=1e-6,
    )
    assert m.data.dtype == np.float32
    snapshot = m.preview()
    assert not np.shares_memory(snapshot, m.data)
    for _ in range(50):
        m.integrate(p)
    assert m.data[0, 7] == 20
    assert snapshot[0, 7] == 1.5


def test_hash_lookup_collision_and_capacity():
    n = 1500
    m = Map(capacity=n)
    p = grid(0, n)
    rng = np.random.default_rng(250)
    for batch in np.array_split(p[rng.permutation(n)], 9):
        m.integrate(batch)
    assert len(m.data) == n
    m.integrate(p[::-1])
    assert np.all(m.data[:, 7] == 2)
    assert len(np.unique(m.keys)) == n
    m.integrate(grid(n, 2 * n))
    assert len(m.data) == n
    m.integrate(p)
    assert np.all(m.data[:, 7] == 3)


def test_rebin_only_on_overflow_and_keep_old_weights():
    m = Map(capacity=10_000)
    p = grid(0, 10_000)
    for _ in range(3):
        m.integrate(p)
    assert len(m.data) == 10_000 and m.voxel == 0.008
    extra = grid(10_200, 100)
    m.integrate(extra)
    assert m.voxel == 0.012
    assert len(m.data) < 10_000
    # A coarser voxel can now receive more than one pixel from the same frame.
    added = len(np.unique(np.floor(extra[:, :3] / m.voxel), axis=0))
    assert m.data[:, 7].sum() == 30_000 + added
    assert len(m.keys) == len(np.unique(m.keys))
    assert np.all(m.data[:, 6] >= 0.6 * m.voxel)


def test_dense_preview_stable_and_complete_export():
    m = Map()
    assert m.capacity == 2_000_000
    for start in range(0, 500_000, 25_000):
        m.integrate(grid(start, 25_000))
    assert m.data.shape == (500_000, 11)
    first = m.preview()
    assert first.shape == (400_000, 11) and not np.shares_memory(first, m.data)
    assert np.min(first[:, 6]) > 0.006
    assert np.all(m.data[:, 6] == 0.006)
    assert np.ptp(first[:, 0]) > 15 and np.ptp(first[:, 1]) > 1.95
    p = grid(0, 500_000)
    p[:, 3] = 1.0
    m.integrate(p)
    second = m.preview()
    np.testing.assert_array_equal(first[:, :3], second[:, :3])
    assert (second[:, 3] > 0.5).all() and (second[:, 7] == 2).all()
    assert len(m.data) == 500_000 and np.all(first[:, 7] == 1)


def test_mixed_batches_match_voxel_reference():
    rng = np.random.default_rng(33)
    m = Map(capacity=7000)
    codes = rng.integers(-25, 25, size=(4200, 3))
    ref = {}
    for _ in range(12):
        ids = rng.choice(len(codes), 2100)
        chosen = codes[ids]
        points = grid(0, len(ids))
        points[:, :3] = (chosen + rng.uniform(0.1, 0.9, chosen.shape)) * m.voxel
        points[:, 3] = rng.random(len(ids))
        m.integrate(points)
        frame = {}
        for xyz, value in zip(chosen, points[:, 3]):
            frame.setdefault(tuple(xyz), []).append(float(value))
        for xyz, values in frame.items():
            ref.setdefault(xyz, []).append(sum(values) / len(values))
    assert len(m.data) == len(ref)
    coord = np.floor(m.data[:, :3] / m.voxel).astype(int)
    values = [ref[tuple(k)] for k in coord]
    np.testing.assert_array_equal(m.data[:, 7], [len(v) for v in values])
    np.testing.assert_allclose(
        m.data[:, 3], [sum(v) / len(v) for v in values], atol=1e-6
    )


def test_native_order_stable_signed_keys_and_scratch_bounds():
    kernels = Map._load_kernels()
    if not kernels or len(kernels) <= 9 or not kernels[9]:
        pytest.skip("optional stable ordering kernel")
    sort = kernels[9]
    rng = np.random.default_rng(164)
    sentinel = np.iinfo(np.int64).max

    def check(xyz, expected=1):
        keys = (xyz[:, 0] << 42) + (xyz[:, 1] << 21) + xyz[:, 2]
        keys[7::17] = sentinel
        # Two n-element int32 scratch rows, no reads/writes outside the
        # valid prefix of the int64 output. Invalid pixels are omitted.
        n = len(keys)
        order = np.full(n + 2, -1, np.int64)
        temp = np.full(2 * n + 2, -1, np.int32)
        result = sort(keys.ctypes.data, n, order[1:].ctypes.data, temp[1:].ctypes.data)
        assert result == expected
        assert temp[0] == temp[-1] == order[0] == order[-1] == -1
        if not result:
            return
        valid = np.count_nonzero(keys != sentinel)
        reference = np.argsort(keys, kind="stable")[:valid]
        np.testing.assert_array_equal(order[1 : 1 + valid], reference)
        assert np.all(order[1 + valid :] == -1)

    # Exercise skipping zero, one, two and three already ordered suffixes.
    xyz = rng.integers(-32, 32, (5001, 3), dtype=np.int64)
    xyz[::3] = (1, -1, 0)
    for axis in (2, 1, 0):
        check(xyz)
        xyz = xyz[np.argsort(xyz[:, axis], kind="stable")]
    check(xyz)
    for start in (-1 << 20, -1024, (1 << 20) - 2048):
        xyz = rng.integers(0, 2048, (76800, 3), dtype=np.int64) + start
        xyz[0], xyz[1] = start + 2047, start
        check(xyz)
    # An unsorted axis one bin wider must request the NumPy fallback.
    xyz[0], xyz[1] = 1024, -1024
    check(xyz, expected=0)


def test_consistent_backends_and_compaction():
    # Explicitly select the reference path on a second map, including on
    # machines without a built DLL. Small reservoir exercises the LOD paths.
    backend, reference = Map(capacity=10_000), Map(capacity=10_000)
    reference._kernels = None
    backend.PREVIEW_LIMIT = reference.PREVIEW_LIMIT = 2000
    rng = np.random.default_rng(789)
    for start in (0, 1500, 4000, 7200, 12000):
        rows = grid(start, 3500)
        rows[:, 3:6] = rng.random((len(rows), 3))
        rows[:, 7] = rng.uniform(0.4, 1, len(rows))
        rows = np.vstack([rows, rows[:100], rows[:25]])
        rows[-1, 0] = np.nan
        rows[-2, 7] = 0
        rows[-3, 8] = np.inf
        for m in backend, reference:
            m.integrate(rows[::-1])
        assert backend.voxel == reference.voxel
        np.testing.assert_array_equal(backend.keys, reference.keys)
        np.testing.assert_allclose(backend.data, reference.data, rtol=2e-6, atol=1e-6)
        np.testing.assert_allclose(
            backend.preview(), reference.preview(), rtol=2e-6, atol=1e-6
        )
    assert backend.voxel > 0.008


def test_refuse_bad_shape_and_voxel_overflow():
    m = Map(capacity=20)
    bad = grid(0, 1)
    bad[0, 2] = 1e5
    for data in bad, bad[:, :9], bad.ravel():
        with pytest.raises(ValueError):
            m.integrate(data)
    assert len(m.data) == 0
    m.integrate(grid(0, 20))
    assert len(m.data) == 20


def wall(confidence=110, width=80, height=60):
    intrinsics = np.array([60, 52, width // 2, height // 2], "f")
    return Frame(
        time=0,
        rgb=np.zeros((height, width, 3), np.uint8),
        depth=np.full((height, width), 2000, np.uint16),
        confidence=None
        if confidence is None
        else np.full((height, width), confidence, np.uint8),
        kr=intrinsics,
        kd=intrinsics,
        rotation=np.eye(3, dtype="f"),
        translation=np.zeros(3, "f"),
        mode="depth",
    )


def observe(m, frame, times=1, region=None):
    result = []
    for _ in range(times):
        frame.time += 50_000_000
        result.append(m.reconcile(frame, region))
    return result


@pytest.mark.parametrize("confidence", [110, 255, None])
def test_reconcile_consecutive_foreground_only(confidence):
    m = Map(capacity=8)
    p = grid(0, 6)
    p[:, :3] = [
        [0, 0, -1],
        [0, 0, -1.92],
        [0, 0, -2.5],
        [0, 0, 1],
        [1, 0, -1],
        [0.15, 0, -1],
    ]
    for _ in range(3):
        m.integrate(p[-1:])
    m.integrate(p[:-1])
    f = wall(confidence)
    f.depth_time = 1
    assert observe(m, f, 4) == [0] * 4  # repeated depth is a single observation
    f.depth_time = 0
    assert observe(m, f, 4) == [0, 1, 0, 1]
    np.testing.assert_array_equal(np.sort(m.data[:, 2]), np.sort(p[1:5, 2]))
    m.integrate(p)
    assert len(m.data) == 6


@pytest.mark.parametrize(
    "unreliable", ["hole", "edge", "ai", "sparse", "occlusion", "rgb"]
)
def test_reconcile_invalid_neighborhood_breaks_streak(unreliable):
    m = Map(capacity=8)
    p = grid(0, 1)
    p[0, :3] = 0, 0, -1
    m.integrate(p)
    f = wall()
    assert observe(m, f, 2) == [0, 0]
    if unreliable == "hole":
        f.depth[30, 40] = 0
    elif unreliable == "edge":
        f.depth[29, 40] = 1450
    elif unreliable == "ai":
        f.confidence[30, 40] = 96
    elif unreliable == "sparse":
        f.depth.fill(0)
        f.depth[30, 40] = 2000
    elif unreliable == "rgb":
        f.depth = f.confidence = None
    else:
        f.depth.fill(600)
    assert observe(m, f) == [0]
    f = wall()
    f.time = 150_000_000
    assert observe(m, f, 3) == [0, 0, 1]
    assert not len(m.data)


def test_reconcile_sparse_neighbours_minimum_seven():
    m = Map(capacity=8)
    p = grid(0, 1)
    p[0, :3] = 0, 0, -1
    m.integrate(p)
    f = wall()
    f.depth[29, 39:41] = 0
    f.confidence[29, 41] = 96
    assert observe(m, f, 5) == [0] * 5
    f.confidence[29, 41] = 110
    assert observe(m, f, 3) == [0, 0, 1]


def test_reconcile_growing_tail_cannot_starve_old_rows():
    m = Map(capacity=200)
    m.CHECK_LIMIT = 12
    p = grid(0, 200)
    p[:, 0] = (np.arange(200) % 20 - 9.5) * 0.008
    p[:, 1] = (np.arange(200) // 20 - 4.5) * 0.008
    p[:, 2] = -2
    p[[0, 12], 2] = -1
    m.integrate(p[:12])
    m.integrate(p[12:16])
    f = wall()
    # Hide row zero during the first window, then reveal it while growing
    # the tail by a fresh conflicting voxel on every subsequent frame.
    f.depth.fill(1000)
    assert observe(m, f) == [0]
    f.depth.fill(2000)
    for i in range(16, 28):
        p[i, 2] = -1
        m.integrate(p[i : i + 1])
        observe(m, f)
    assert not np.any(np.all(m.data[:, :3] == p[0, :3], axis=1))
    assert_valid_map(m)


def test_preview_buffer_lifetime_including_views():
    m = Map(capacity=100)
    m.PREVIEW_LIMIT = 10
    m.integrate(grid(0, 50))
    view = m.preview()[::2]
    retained = view.copy()
    for _ in range(6):
        m.integrate(grid(0, 50))
        image = m.preview()
        assert not np.shares_memory(view, image)
        image.flags.writeable = False
    np.testing.assert_array_equal(view, retained)


def test_full_resolution_buffer_reuse_across_growth_and_deletion():
    m = Map(capacity=80_000)
    m.integrate(grid(0, 32_768), eye=[0, 0, 0])
    first = m.preview()
    first.flags.writeable = False
    pointer = first.ctypes.data
    alias = np.asarray(first)[::19, :4]
    held = alias.copy()
    rays = first.observed
    old_rays = rays.copy()
    del first
    m.integrate(grid(0, 32_768), eye=[0, 0, -2])
    second = m.preview()
    assert not np.shares_memory(second, alias)
    np.testing.assert_array_equal(alias, held)
    np.testing.assert_array_equal(rays, old_rays)
    assert np.any(second.observed != rays)
    del alias
    # Once the final view releases the buffer it can be reused safely.
    recycled = m.preview()
    assert recycled.ctypes.data == pointer
    del recycled
    m.integrate(grid(32_768, 40_000), eye=[0, 0, 0])
    large = m.preview()
    np.testing.assert_array_equal(large, m.data)
    m._erase(np.arange(38_000, dtype=np.int32))
    current = m.preview()
    np.testing.assert_array_equal(current, m.data)
    np.testing.assert_array_equal(current.observed, m.observed)
    assert not np.shares_memory(large, current)
    assert np.all(large[:32_768, 7] == 2)


def test_observations_first_and_widest_ray_preserve_ply():
    m, plain = Map(capacity=4), Map(capacity=4)
    p = grid(0, 1)
    p[0, :3] = 0, 0, 0
    m.integrate(p)
    plain.integrate(p)
    assert type(m.preview()) is np.ndarray
    assert m.observed.dtype == np.uint32 and m.observed.tolist() == [0]
    for eye, expected in (
        ([0, 0, 0], 0),
        ([0, 0, 1], 0x8080),
        ([0, 0, 2], 0x8080),
        ([1, 0, 0], 0x80FF8080),
        ([0, 0, -1], 0xFFFF8080),
        ([0, 1, 0], 0xFFFF8080),
    ):
        m.integrate(p, eye=eye)
        plain.integrate(p)
        assert m.observed.tolist() == [expected]
    np.testing.assert_array_equal(plain.data, m.data)
    assert to_ply(plain.data) == to_ply(m.data)
    for bad in ([0, 0], [0, 0, np.nan], [[0, 0, 1]]):
        with pytest.raises(ValueError, match="camera"):
            m.integrate(p, eye=bad)


def test_observations_use_fused_positions_and_follow_deletions():
    m = Map(capacity=4200)
    m.PREVIEW_LIMIT = 1750
    p = grid(0, 4000)
    eye = np.array([1.5, -3.2, -1.0], "f")
    near = p.copy()
    near[:, 0] += 0.003
    m.integrate(p)
    m.integrate(np.vstack((near, p)), eye)
    expected = visibility.encode(eye - m.data[:, :3])
    np.testing.assert_array_equal(m.observed, expected)
    old = m.preview()
    original = old.observed.copy()
    kept = old[:, :3].copy()
    assert not old.observed.flags.writeable and old.observed.flags.c_contiguous
    assert not np.shares_memory(old.observed, m.observed)
    np.testing.assert_array_equal(old.observed, visibility.encode(eye - old[:, :3]))
    for remove in (
        np.arange(0, 2200, 2, dtype=np.int32),
        np.arange(1500, dtype=np.int32),
    ):
        m._erase(remove)
        snap = m.preview()
        np.testing.assert_array_equal(
            snap.observed, visibility.encode(eye - snap[:, :3])
        )
        np.testing.assert_array_equal(
            m.observed, visibility.encode(eye - m.data[:, :3])
        )
    size = len(m.data)
    m.integrate(p)
    assert not m.observed[size:].any()
    m.integrate(p, eye=-eye)
    np.testing.assert_array_equal(old.observed, original)
    np.testing.assert_array_equal(old[:, :3], kept)


@pytest.mark.parametrize("path", ["default", "legacy", "numpy"])
def test_observations_merge_during_compaction(path):
    m = Map(capacity=10_000)
    if path == "numpy":
        m._kernels = None
    elif path == "legacy" and m._kernels:
        m._kernels = m._kernels[:4] + (None, None)
    p = grid(0, 10_000)
    p[:2, :3] = [[0.007, 0.01, -1], [0.009, 0.01, -1]]
    m.integrate(p[:1], eye=p[0, :3] + [0, 0, 1])
    m.integrate(p[1:2], eye=p[1, :3] + [0, 0, -1])
    m.integrate(p[2:])
    extra = grid(100_000, 1)
    m.integrate(extra, eye=extra[0, :3] + [1, 0, 0])
    assert m.voxel == 0.012
    assert m.observed[m.data[:, 1] > 0].tolist() == [0xFFFF8080]
    assert m.observed[-1] == 0x80FF
    assert np.count_nonzero(m.observed) == 2


def test_observations_across_chunks_and_repeated_angles():
    a, b = Map(capacity=66_000), Map(capacity=66_000)
    b._kernels = None
    rng = np.random.default_rng(142)
    for m in a, b:
        m.PREVIEW_LIMIT = 10_000
    p = grid(0, 66_000)
    for eye in rng.uniform(-4, 4, (4, 3)):
        for m in a, b:
            m.integrate(p, eye)
        np.testing.assert_array_equal(a.observed, b.observed)
    for m in a, b:
        m.integrate(grid(100_000, 1000))
        assert m.voxel == 0.012 and np.count_nonzero(m.observed) > 20_000
    np.testing.assert_array_equal(a.observed, b.observed)
    np.testing.assert_array_equal(a.preview().observed, b.preview().observed)


def test_reconcile_intrinsics_transformed_region_and_image_bounds():
    m = Map(capacity=8)
    f = wall()
    f.rotation = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], "f")
    f.translation = np.array([0.5, 1, 2], "f")
    f.kd = np.array([100, 80, 32, 23], "f")
    f.depth.fill(0)
    f.depth[14:17, 41:44] = 1800
    f.depth[14:17, 51:54] = 1800
    f.depth[14:17, :2] = 1800
    p = grid(0, 3)
    p[:, :3] = (
        np.array([[0.1, 0.1, -1], [0.2, 0.1, -1], [-0.32, 0.1, -1]], "f") @ f.rotation.T
        + f.translation
    )
    m.integrate(p)
    assert observe(m, f, 3, (*p[0, :3], 0.06)) == [0, 0, 1]
    np.testing.assert_array_equal(np.sort(m.data[:, 2]), np.sort(p[1:, 2]))
    assert observe(m, f, 3) == [0, 0, 1]
    np.testing.assert_array_equal(m.data[0, :3], p[2, :3])


def assert_valid_map(m):
    n = len(m.data)
    assert len(np.unique(m.keys)) == n
    np.testing.assert_array_equal(np.sort(m._table[m._table != 0]), np.arange(1, n + 1))
    np.testing.assert_array_equal(m._table[m._locate(m.keys)], np.arange(1, n + 1))
    if n <= m.PREVIEW_LIMIT:
        np.testing.assert_array_equal(m.preview(), m.data)
    else:
        np.testing.assert_array_equal(np.sort(m._order[:n]), np.arange(n))
        np.testing.assert_array_equal(m._reverse[m._order[:n]], np.arange(n))
        expected = m.data[m._order[: m.PREVIEW_LIMIT]]
        expected[:, 6] *= np.sqrt(n / m.PREVIEW_LIMIT)
        np.testing.assert_array_equal(m.preview(), expected)


def test_large_erase_moves_rows_and_preserves_probe_chains():
    rng = np.random.default_rng(11007)
    a, b = Map(capacity=42000), Map(capacity=42000)
    b._kernels = None
    for m in a, b:
        m.PREVIEW_LIMIT = 12000
        m.integrate(grid(0, 42000), eye=(0, 0, 0))
    for i in range(4):
        # Alternate monotone GPU indices and unsorted int64 eviction indices.
        ids = rng.choice(len(a.data), 8192, replace=False)
        if i % 2 == 0:
            ids = np.sort(ids).astype(np.int32)
        for m in a, b:
            before = m.keys.copy()
            holes, donors = m._erase(ids)
            assert holes.dtype == donors.dtype == np.int32
            np.testing.assert_array_equal(m.keys[holes], before[donors])
            np.testing.assert_array_equal(
                np.sort(m.keys), np.sort(np.delete(before, ids))
            )
            assert_valid_map(m)
        np.testing.assert_array_equal(a.data, b.data)
        np.testing.assert_array_equal(a.observed, b.observed)
        np.testing.assert_array_equal(a.preview().observed, b.preview().observed)
        np.testing.assert_array_equal(a.preview(), b.preview())
    for m in a, b:
        for bad in ([-1], [0, 0], [len(m.data)]):
            with pytest.raises(ValueError, match="removal"):
                m._erase(bad)
        m.integrate(grid(0, 42000))
        assert len(m.data) == 42000
        assert_valid_map(m)


@pytest.mark.parametrize("limit", [34000, 145000])
def test_inplace_compaction_matches_fresh_map(limit):
    # More than three chunks exercise overlapping and disjoint source rows.
    # The larger LOD limit also checks a transition back to full detail.
    n = 202_000
    m, fresh = Map(capacity=n), Map(voxel=0.012, capacity=n)
    fresh._kernels = None
    m.PREVIEW_LIMIT = fresh.PREVIEW_LIMIT = limit
    for i in range(0, n, 50500):
        m.integrate(grid(i, 50500), eye=(0.25 * i / n, 0.3, -0.7))
    snapshot = m.preview()
    kept = snapshot.copy(), snapshot.observed.copy()
    for i in range(0, n, 65536):
        fresh._batch(
            m.data[i : i + 65536], rebuilding=True, inherited=m.observed[i : i + 65536]
        )
    extra = grid(n + 6000, 8000)
    for cloud in m, fresh:
        cloud.integrate(extra)
        assert cloud.voxel == 0.012 and not cloud._observed[len(cloud.data) :].any()
        assert_valid_map(cloud)
    np.testing.assert_array_equal(m.keys, fresh.keys)
    np.testing.assert_allclose(m.data, fresh.data, atol=1e-6)
    np.testing.assert_array_equal(m.observed, fresh.observed)
    np.testing.assert_array_equal(m.preview().observed, fresh.preview().observed)
    np.testing.assert_array_equal(snapshot, kept[0])
    np.testing.assert_array_equal(snapshot.observed, kept[1])


@pytest.mark.parametrize("numpy", [False, True])
def test_overflow_callback_sees_no_reservations(numpy):
    class EvictingMap(Map):
        def _compact(self, samples, eye):
            assert (self._table >= 0).all()
            self._erase(np.arange(len(samples), dtype=np.int32))
            self._batch(samples, eye=eye)

    m = EvictingMap(capacity=10000)
    if numpy:
        m._kernels = None
    m.integrate(grid(0, 9900))
    m.integrate(grid(11000, 2500))
    assert m.voxel == 0.008 and len(m.data) == 9900
    assert_valid_map(m)


def test_reconcile_bounded_windows_hash_lod_and_reinsert():
    m, reference = Map(capacity=4000), Map(capacity=4000)
    reference._kernels = None
    rng = np.random.default_rng(933)
    p = grid(0, 4000)
    p[:, 0] = (np.arange(4000) % 80 - 39.5) * 0.008
    p[:, 1] = (np.arange(4000) // 80 - 24.5) * 0.008
    p[rng.random(4000) < 0.4, 2] = -2
    for cloud in (m, reference):
        cloud.CHECK_LIMIT = 750
        cloud.REMOVE_LIMIT = 175
        cloud.PREVIEW_LIMIT = 1750
        cloud.integrate(p)
    f = wall()
    for _ in range(50):
        f.time += 50_000_000
        n = len(m.data)
        dropped = m.reconcile(f)
        assert dropped == reference.reconcile(f)
        assert 0 <= dropped <= m.REMOVE_LIMIT and len(m.data) == n - dropped
        assert_valid_map(m)
        np.testing.assert_array_equal(m.data, reference.data)
        np.testing.assert_array_equal(m.preview(), reference.preview())
        if not dropped and len(m.data) == np.count_nonzero(p[:, 2] == -2):
            break
    assert len(m.data) == np.count_nonzero(p[:, 2] == -2)
    assert len(m.data) < m.PREVIEW_LIMIT
    for cloud in (m, reference):
        cloud.integrate(p)
        assert len(cloud.data) == 4000
        assert_valid_map(cloud)
        np.testing.assert_array_equal(cloud.data[:, 7], 1 + (cloud.data[:, 2] == -2))


def benchmark():
    """Run 'python -m tests.test_map' for a synthetic map-only throughput check."""
    import time

    import psutil

    m = Map()
    clock = time.perf_counter
    proc = psutil.Process()
    baseline = proc.memory_info().rss
    insert_ms, snapshot_ms, update_ms = [], [], []
    step = 50_000
    for start in range(0, m.capacity, step):
        samples = grid(start, step)
        begin = clock()
        m.integrate(samples)
        end = clock()
        snap = m.preview()
        insert_ms.append((end - begin) * 1000)
        snapshot_ms.append((clock() - end) * 1000)
    assert len(m.data) == 2_000_000 and len(snap) == 400_000
    print(
        "Native" if m._kernels else "NumPy",
        "synthetic grid",
        len(m.data),
        "voxels",
        len(snap),
        "preview points",
        step,
        "points/batch",
        round((proc.memory_info().rss - baseline) / 2**20, 2),
        "MiB RSS increase",
    )
    for start in range(0, m.capacity, step):
        samples = grid(start, step)
        begin = clock()
        m.integrate(samples)
        update_ms.append((clock() - begin) * 1000)
    assert len(m.data) == 2_000_000 and np.all(m.data[:, 7] == 2)
    frame = wall(width=256, height=192)
    frame.depth.fill(1000)
    reconcile_ms = []
    for _ in range(40):
        begin = clock()
        assert observe(m, frame) == [0]
        reconcile_ms.append((clock() - begin) * 1000)
    for name, values in (
        ("insert", insert_ms),
        ("preview over 1M", snapshot_ms[20:]),
        ("update", update_ms),
        ("reconcile 256x192, no conflict", reconcile_ms),
    ):
        print(name, "P50/P95 (ms)", np.round(np.percentile(values, [50, 95]), 2))
    extra = grid(m.capacity, step)
    begin = clock()
    m.integrate(extra)
    print(
        "Overflow (ms)",
        round((clock() - begin) * 1000, 2),
        "new voxel (m)",
        m.voxel,
        "new size",
        len(m.data),
    )
    assert m.voxel == 0.012 and 800_000 < len(m.data) < m.capacity
    rng = np.random.default_rng(13786)
    erase_ms = []
    for _ in range(30):
        drop = np.sort(rng.choice(len(m.data), m.REMOVE_LIMIT, replace=False)).astype(
            np.int32
        )
        begin = clock()
        m._erase(drop)
        erase_ms.append((clock() - begin) * 1000)
    print(
        "erase",
        m.REMOVE_LIMIT,
        "P50/P95 (ms)",
        np.round(np.percentile(erase_ms, [50, 95]), 2),
    )


if __name__ == "__main__":
    benchmark()
