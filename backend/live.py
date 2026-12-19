"""Bounded camera-centred map. Time and viewer motion never evict geometry."""

import numpy as np

from . import native
from .fusion import Map

RADII = (1, 1.5, 2, 3, 5, 8, 12, 16)
DEFAULT_RADIUS = 5.0
CAPACITY = 320_000
_metrics = native._kernel(
    "rg_live_metrics", [native.ptr, native.integer] + [native.ptr] * 5
)


_candidates = native._kernel(
    "rg_live_candidates", [native.ptr] * 3 + [native.integer] * 3 + [native.ptr] * 6
)


def _distances(rows, eye):
    delta = rows[:, :3] - eye
    return np.einsum("ij,ij->i", delta, delta)


def _rank(rows, keys, eye, ranks, distances):
    if _metrics is not None:
        _metrics(
            rows.ctypes.data,
            len(rows),
            eye.ctypes.data,
            None,
            keys.ctypes.data,
            ranks.ctypes.data,
            distances.ctypes.data,
        )
        return
    # SplitMix64 finalizer, identical to hash_cell in voxel.c. Row numbers
    # change on erasure, but a voxel's coverage priority must never flicker.
    h = keys.view(np.uint64)
    h = (h ^ (h >> 30)) * np.uint64(0xBF58476D1CE4E5B9)
    h = (h ^ (h >> 27)) * np.uint64(0x94D049BB133111EB)
    ranks[:] = h ^ (h >> 31)
    distances[:] = _distances(rows, eye)


def _lowest(values, count):
    """Select exactly count, retaining old rows first on equal priorities."""
    cut = np.partition(values, count - 1)[count - 1]
    keep = values <= cut
    excess = np.count_nonzero(keep) - count
    if excess:
        keep[np.flatnonzero(values == cut)[-excess:]] = False
    return keep


class LiveMap(Map):
    def __init__(
        self, capacity=CAPACITY, *, voxel=0.008, gpu_clean=False, radius=DEFAULT_RADIUS
    ):
        if not 10_000 <= capacity <= self.PREVIEW_LIMIT or radius not in RADII:
            raise ValueError("invalid live dimensions")
        self.CHECK_LIMIT = capacity
        super().__init__(voxel=voxel, capacity=capacity, gpu_clean=gpu_clean)
        self.live_radius = float(radius)
        self.expired = 0

    def reach(self, eye):
        if not self._size:
            return None
        eye = np.ascontiguousarray(eye, dtype="f").reshape(3)
        if _metrics is None:
            peak = _distances(self.data, eye).max()
        else:
            result = np.empty(1, "f")
            _metrics(
                self.data.ctypes.data,
                self._size,
                eye.ctypes.data,
                result.ctypes.data,
                None,
                None,
                None,
            )
            peak = result[0]
        return round(float(np.sqrt(peak)), 3)

    def prune(self, eye):
        """CPU fallback. On GL both masks come from the same rescan dispatch."""
        ids = np.flatnonzero(_distances(self.data, eye) > self.live_radius**2)
        if len(ids):
            self._expire(ids)

    def _erase(self, removed):
        holes, donors = super()._erase(removed)
        self._votes[holes] = 0
        self._stop = min(self._stop, self._size)
        return holes, donors

    def _expire(self, ids, cleared=()):
        # Distance and free-space masks are mutually exclusive. Move each
        # surviving row at most once, even when both apply in the same frame.
        removed = np.sort(np.concatenate((ids, cleared))) if len(cleared) else ids
        if len(removed) == self._size:
            self._observed[: self._size] = 0
            self._reset(reuse=True)
        else:
            self._erase(removed)
        self.expired += len(ids)

    def _incoming(self, samples, origin, codes, order, ranks, distances):
        # All pixels of one voxel have one candidate ID, even if it is
        # already in the map and about to be removed for capacity.
        n = self._size
        if _candidates is not None and self._kernels is not None:
            order = np.ascontiguousarray(order, dtype=np.int64)
            ids = np.empty(len(order), np.int32)
            count = _candidates(
                samples.ctypes.data,
                codes.ctypes.data,
                order.ctypes.data,
                len(order),
                n,
                len(self._table) - 1,
                self.keys.ctypes.data,
                self._table.ctypes.data,
                origin.ctypes.data,
                ranks.ctypes.data,
                distances.ctypes.data,
                ids.ctypes.data,
            )
            return count, ids
        ordered = codes[order]
        starts = np.r_[0, 1 + np.flatnonzero(ordered[1:] != ordered[:-1])]
        keys = ordered[starts]
        slots = self._locate(keys)
        entries = self._table[slots]
        unseen = entries < 0
        self._table[slots[unseen]] = 0
        additions = np.flatnonzero(unseen)
        count = n + len(additions)
        _rank(
            samples[order[starts[additions]]],
            keys[additions],
            origin,
            ranks[n:count],
            distances[n:count],
        )
        entries[unseen] = np.arange(n + 1, count + 1)
        return count, np.repeat(entries - 1, np.diff(np.r_[starts, len(order)]))

    def _compact_live(self, samples, eye, codes, order):
        if self._pending is not None:
            self._flush_pending(eye)
            self._pending = np.zeros(self.capacity, bool)
        origin = eye if eye is not None else np.zeros(3, "f")
        # Reserve 40% of the budget for stable coverage of the whole sphere.
        # Fill the remainder by distance. No protected point is exempt from
        # radius pruning or free-space evidence on subsequent frames.
        n = self._size
        ranks = np.empty(n + len(order), np.uint32)
        distances = np.empty(len(ranks), "f")
        _rank(self.data, self.keys, origin, ranks[:n], distances[:n])
        count, ids = self._incoming(samples, origin, codes, order, ranks, distances)
        protected = _lowest(ranks[:count], self.capacity * 2 // 5)
        priority = np.where(protected, np.float32(-1), distances[:count])
        remove = ~_lowest(priority, self.capacity)
        outgoing = np.flatnonzero(remove[: self._size])
        accepted = ~remove[ids]
        if not accepted.all():
            samples = samples[order[accepted]]
        if len(outgoing):
            self._expire(outgoing)
        if len(samples):
            self._batch(samples, eye=eye)

    def accumulated(self, *, gpu_clean=False, capacity=2_000_000):
        """Promote without rounding positions or losing two-sided visibility."""
        cloud = Map(voxel=self.voxel, capacity=capacity, gpu_clean=gpu_clean)
        n = self._size
        cloud._rows[:n] = self.data
        cloud._codes[:n] = self.keys
        cloud._observed[:n] = self.observed
        cloud._has_observations = self._has_observations
        if self._groups is not None:
            cloud._groups = np.zeros(cloud.capacity, np.uint32)
            cloud._groups[:n] = self._groups[:n]
        cloud._table[cloud._locate(self.keys)] = np.arange(1, n + 1, dtype=np.int32)
        cloud._size = n
        return cloud
