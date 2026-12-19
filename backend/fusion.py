import logging

import numpy as np

from . import native


# x y z, sRGB [0,1], tangent sigma (m), accumulated weight, normal xyz
def surface_normals(d, valid, u, v, x, y, z, fx, fy, rotation):
    # Central differences in camera space. Reject gaps and depth discontinuities.
    left, right = np.maximum(0, u - 1), np.minimum(d.shape[1] - 1, u + 1)
    top, bottom = np.maximum(0, v - 1), np.minimum(d.shape[0] - 1, v + 1)
    usable = (
        valid[v, left]
        & valid[v, right]
        & valid[top, u]
        & valid[bottom, u]
        & (right - left == 2)
        & (bottom - top == 2)
    )
    near = d[v, u].astype("f")
    l, r, t, b = [
        a.astype("f") for a in (d[v, left], d[v, right], d[top, u], d[bottom, u])
    ]
    for neighbor in (l, r, t, b):
        usable &= np.abs(neighbor - near) < 0.04 * near + 12
    dx = (r - l) * 0.0005 * fx
    dy = (b - t) * 0.0005 * fy
    normals = np.column_stack((dx, -dy, z + x * dx + y * dy))
    normals /= np.maximum(1e-6, np.linalg.norm(normals, axis=1, keepdims=True))
    normals[~usable] = 0
    return normals @ rotation.T


def project(frame, limit=76800, phase=0):
    d = frame.depth
    if d is None:
        return np.empty((0, 11), np.float32)
    accelerated = native.project(frame, limit, phase)
    if accelerated is not None:
        return accelerated
    valid = (d >= 200) & (d <= 8000)
    if frame.confidence is not None:
        valid &= frame.confidence >= 96
    indices = np.flatnonzero(valid)
    step = max(1.0, len(indices) / limit)
    if step > 1:
        # Move within each sampling interval on successive frames so the same
        # depth pixels aren't dropped for an entire scan.
        offsets = (np.arange(limit) + (phase * 0.61803398875) % 1) * step
        indices = indices[offsets.astype(np.intp)]
    v, u = np.divmod(indices.astype(np.int32), d.shape[1])
    fx, fy, cx, cy = frame.kd
    x = (u.astype("f") - cx) / fx
    y = (v.astype("f") - cy) / fy
    rx, ry, px, py = frame.kr
    i = np.rint(x * rx + px).astype(int)
    j = np.rint(y * ry + py).astype(int)
    h, w = frame.rgb.shape[:2]
    ok = (i >= 0) & (j >= 0) & (i < w) & (j < h)
    v, u = v[ok], u[ok]
    z = d[v, u].astype("f") * 0.001
    xyz = (
        np.column_stack((x[ok] * z, -y[ok] * z, -z)) @ frame.rotation.T
        + frame.translation
    )
    colors = frame.rgb[j[ok], i[ok]].astype("f") / 255
    weight = (
        np.ones_like(z)
        if frame.confidence is None
        else frame.confidence[v, u].astype("f") / 255
    )
    sigma = np.clip(0.72 * z * np.float32(np.sqrt(step)) / min(fx, fy), 0.004, 0.045)
    normals = surface_normals(d, valid, u, v, x[ok], y[ok], z, fx, fy, frame.rotation)
    return np.column_stack((xyz, colors, sigma, weight, normals)).astype("f")


class Map:
    """Dense point rows, indexed by a sparse, open-addressed voxel table.

    The caller serializes reconcile(), integrate() and any copy of data for
    export. preview() returns its own buffer.
    """

    PREVIEW_LIMIT = 400_000
    CHECK_LIMIT = 120_000
    REMOVE_LIMIT = 8_192

    def __init__(self, voxel=0.008, capacity=2_000_000, *, gpu_clean=False):
        from collections import deque

        from .carve import Carver

        if not np.isfinite(voxel) or voxel <= 0 or capacity <= 0:
            raise ValueError("invalid map dimensions")
        self.voxel = float(voxel)
        self.capacity = int(capacity)
        self._carver = Carver(gpu_clean, self.capacity) if gpu_clean else None
        self._kernels = self._load_kernels()
        self._scratch = None
        self._pending = None
        self._defer_preview = False
        self._groups = None
        self._group = 0
        self._mirror_updates = None
        self._snapshots = deque(maxlen=2)
        self._reset()

    @staticmethod
    def _load_kernels():
        import ctypes as ct

        from .native import lib

        if (
            lib is None
            or not hasattr(lib, "rg_voxel_keys")
            or not hasattr(lib, "rg_voxel_fuse")
        ):
            return None
        ptr, integer, f32 = ct.c_void_p, ct.c_int32, ct.c_float
        encode, fuse = lib.rg_voxel_keys, lib.rg_voxel_fuse
        encode.argtypes = [ptr, integer, f32, ptr]
        encode.restype = integer
        fuse.argtypes = [
            ptr,
            ptr,
            ptr,
            integer,
            integer,
            integer,
            ct.c_uint32,
            ptr,
            ptr,
            ptr,
            f32,
            integer,
            integer,
            ptr,
            ptr,
            ptr,
            ptr,
            ptr,
        ]
        fuse.restype = integer
        vote = getattr(lib, "rg_voxel_rescan", None)
        if vote is not None:
            vote.argtypes = [ptr, integer, ptr, ptr, integer, integer, ptr, ptr, f32]
            vote.restype = integer
        preview = getattr(lib, "rg_voxel_preview", None)
        if preview is not None:
            preview.argtypes = [ptr, ptr, integer, ct.c_double]
            preview.restype = None
        observe = getattr(lib, "rg_voxel_observe", None)
        if observe is not None:
            observe.argtypes = [ptr, ptr, integer, integer, integer, ptr, ptr]
            observe.restype = None
        combine = getattr(lib, "rg_voxel_combine", None)
        if combine is not None:
            combine.argtypes = [ptr, ptr, ptr, ptr, integer, ptr]
            combine.restype = None
        erase = getattr(lib, "rg_voxel_erase", None)
        sample = getattr(lib, "rg_voxel_sample", None)
        slots = getattr(lib, "rg_voxel_slots", None)
        if erase and sample and slots:
            erase.argtypes = [ptr] * 4 + [
                ct.c_uint32,
                integer,
                ptr,
                integer,
                ptr,
                ptr,
                integer,
            ]
            erase.restype = integer
            sample.argtypes = [ptr] * 6 + [integer] * 3 + [ptr, integer, ptr]
            sample.restype = None
            slots.argtypes = [ptr] * 6 + [integer]
            slots.restype = None
            sort = getattr(lib, "rg_voxel_order", None)
            if sort is not None:
                sort.argtypes = [ptr, integer, ptr, ptr]
                sort.restype = integer
            return (
                encode,
                fuse,
                vote,
                preview,
                observe,
                combine,
                erase,
                sample,
                slots,
                sort,
            )
        return encode, fuse, vote, preview, observe, combine

    def _native_batch(self, samples, rebuilding, eye, inherited):
        encode, fuse = self._kernels[:2]
        sort = self._kernels[9] if len(self._kernels) > 9 else None
        n = len(samples)
        if self._scratch is None or len(self._scratch[0]) < n:
            # Leave room for small fluctuations in the next valid pixel count.
            capacity = min(self.capacity, (n + 4095) & ~4095)
            self._scratch = (
                np.empty(capacity, np.int64),
                np.empty((4, capacity), np.int32),
                np.empty(1, np.int32),
                np.empty(capacity, np.int64) if sort else None,
            )
        codes, work, count, order = self._scratch
        valid = encode(samples.ctypes.data, n, self.voxel, codes.ctypes.data)
        if valid < 0:
            raise ValueError("position outside voxel index range")
        if valid == 0:
            return
        # Stable ordering gives both backends identical voxel insertion order
        # and therefore the same deterministic preview reservoir.
        # The sort borrows the first 2*n int32 entries of the fusion scratch
        # for alternating index passes. The final int64 output stays separate.
        if not (
            sort
            and order is not None
            and n >= 512
            and sort(codes.ctypes.data, n, order.ctypes.data, work.ctypes.data)
        ):
            order = np.argsort(codes[:n], kind="stable").astype(np.int64, copy=False)
        start = self._size
        size = fuse(
            samples.ctypes.data,
            codes.ctypes.data,
            order.ctypes.data,
            valid,
            start,
            self.capacity,
            len(self._table) - 1,
            self._rows.ctypes.data,
            self._codes.ctypes.data,
            self._table.ctypes.data,
            self.voxel * 0.6,
            20 if rebuilding else 1,
            not rebuilding and self.capacity >= 10_000 and self.voxel < 0.07,
            *(v.ctypes.data for v in work),
            count.ctypes.data,
        )
        if size < 0:
            if self.live_radius:
                self._compact_live(samples, eye, codes[:n], order[:valid])
                return
            self._compact(samples, eye)
            return
        self._size = size
        if inherited is not None:
            self._inherit(inherited, codes, order[:valid], work[2])
        self._finish_batch(start, work[0, : count[0]], eye)

    def _finish_batch(self, start, changed, eye):
        if self._groups is not None:
            self._groups[start : self._size] = self._group
        if self._carver:
            self._carver.touch(start, self._size, changed)
        self._touch_mirror(start, self._size, changed)
        # Keep orientation metadata independent of the geometry and weights.
        # A repeated pixel in the same voxel contributes only one sight line.
        if eye is not None and self._pending is not None:
            self._pending[changed] = True
            self._pending[start : self._size] = True
        elif eye is not None:
            self._has_observations = True
            if self._kernels and self._kernels[4]:
                self._kernels[4](
                    self._rows.ctypes.data,
                    changed.ctypes.data,
                    len(changed),
                    start,
                    self._size,
                    eye.ctypes.data,
                    self._observed.ctypes.data,
                )
            else:
                from .visibility import observe

                ids = np.concatenate(
                    (changed, np.arange(start, self._size, dtype=np.int32))
                )
                self._observed[ids] = observe(
                    self._observed[ids], eye - self._rows[ids, :3]
                )
        self._refresh_preview(start, changed)

    def _flush_pending(self, eye):
        # A frame larger than the entire map needs multiple geometry batches.
        # Record only the final fused position, not each intermediate one.
        pending = self._pending
        self._pending = None
        rows = np.flatnonzero(pending).astype(np.int32)
        self._finish_batch(self._size, rows, eye)

    def _inherit(self, inherited, codes, order, dest):
        # During compaction the geometry kernel has already found the target
        # row of every group. Preserve its first ray and the farthest second.
        self._has_observations = True
        if self._kernels and self._kernels[5]:
            self._kernels[5](
                inherited.ctypes.data,
                codes.ctypes.data,
                order.ctypes.data,
                dest.ctypes.data,
                len(order),
                self._observed.ctypes.data,
            )
            return
        from .visibility import combine

        sorted_codes = codes[order]
        pos = np.r_[0, np.flatnonzero(sorted_codes[1:] != sorted_codes[:-1]) + 1]
        stop = np.r_[pos[1:], len(order)]
        rows = dest[: len(pos)]
        # Process one contributor from each cell at a time, preserving order
        # for duplicate keys in the same chunk and across chunk boundaries.
        while len(rows):
            self._observed[rows] = combine(self._observed[rows], inherited[order[pos]])
            pos += 1
            active = pos < stop
            pos, stop, rows = pos[active], stop[active], rows[active]

    def _reset(self, reuse=False):
        if self._carver:
            self._carver.reset()
        if self._groups is not None:
            self._groups[: self._size] = 0
        self._size = 0
        self._mirror_updates = None
        self._has_observations = False
        if reuse:
            self._table.fill(0)
        else:
            self._rows = np.empty((self.capacity, 11), "f")
            self._codes = np.empty(self.capacity, np.int64)
            self._observed = np.zeros(self.capacity, np.uint32)
            # Row index + 1. Zero is unused. Negative numbers are temporary
            # reservations for concurrent inserts within a single batch.
            self._table = np.zeros(1 << (3 * self.capacity).bit_length(), np.int32)
        if not self._defer_preview:
            self._reservoir = self._sight = self._order = self._reverse = None
        self._rng = np.random.default_rng(0x52475332)
        self._cursor = self._passes = self._stamp = self._stop = self._sweep_end = 0
        self._votes = np.zeros(self.CHECK_LIMIT, np.uint8)

    @property
    def gpu_clean(self):
        return self._carver is not None and bool(self._carver.buffers)

    def close(self):
        if self._carver:
            self._carver.close()
            self._carver = None

    def prepare(self):
        if self._carver:
            try:
                self._carver.prepare()
            except Exception:
                import logging

                logging.getLogger(__name__).exception(
                    "GPU cleanup unavailable, using windowed checks"
                )
                self.close()

    def break_streak(self):
        self._passes = 0
        if self._carver:
            self._carver.restart = True

    @property
    def data(self):
        return self._rows[: self._size]

    def _touch_mirror(self, start, stop, changed):
        if self._mirror_updates is None:
            return
        if len(changed):
            self._mirror_updates.append(changed.copy())
        if stop > start:
            self._mirror_updates.append(np.arange(start, stop, dtype=np.int32))
        if len(self._mirror_updates) > 16:
            self._mirror_updates = None

    def take_mirror_updates(self):
        """One consumer uses None as an invalidation of its GPU copy."""
        updates = self._mirror_updates
        self._mirror_updates = []
        return updates

    @property
    def keys(self):
        return self._codes[: self._size]

    @property
    def observed(self):
        return self._observed[: self._size]

    def preview(self):
        image = self._snapshot()
        if not self._has_observations:
            return image
        from .visibility import with_observations

        directions = self.observed if self._reservoir is None else self._sight
        return with_observations(image, directions.copy())

    def _snapshot(self):
        from weakref import finalize

        if self._reservoir is None and self._size < 32_768:
            return self.data.copy()
        # Full-resolution live maps also copy several MB per frame. Reuse only
        # after the last NumPy view releases its backing memoryview, never
        # while a renderer still reads it. Round up to tolerate fluctuating n.
        source = self.data if self._reservoir is None else self._reservoir
        buffer = self._snapshots.pop() if self._snapshots else None
        if buffer is None or len(buffer) < len(source):
            capacity = min(
                self.capacity, self.PREVIEW_LIMIT, (len(source) + 32767) & ~32767
            )
            buffer = np.empty((capacity, 11), np.float32)
        raw = np.frombuffer(memoryview(buffer), dtype="f", count=source.size)
        finalize(raw.base, self._snapshots.append, buffer)
        image = raw.reshape(source.shape)
        if self._reservoir is None:
            np.copyto(image, source)
            return image
        # A sampled surface has fewer splats per square metre. Keep coverage
        # approximately constant, without changing the full-resolution export.
        gain = np.sqrt(self._size / self.PREVIEW_LIMIT)
        if self._kernels and self._kernels[3]:
            self._kernels[3](
                self._reservoir.ctypes.data, image.ctypes.data, len(image), gain
            )
        else:
            np.copyto(image, self._reservoir)
            image[:, 6] *= gain
        return image

    def _update_slots(self, slots, ids):
        if self._kernels and len(self._kernels) > 6:
            # Internal callers use compact int32 indices. A null slot array
            # means copying the whole preview in order after compaction.
            ids = np.ascontiguousarray(ids, dtype=np.int32)
            if slots is not None:
                slots = np.ascontiguousarray(slots, dtype=np.int32)
            self._kernels[8](
                self._rows.ctypes.data,
                self._observed.ctypes.data,
                self._reservoir.ctypes.data,
                None if self._sight is None else self._sight.ctypes.data,
                None if slots is None else slots.ctypes.data,
                ids.ctypes.data,
                len(ids),
            )
            return
        self._reservoir[slots] = self._rows[ids]
        if self._sight is not None:
            self._sight[slots] = self._observed[ids]

    def _refresh_preview(self, start, changed):
        # Algorithm R samples all occupied voxels with the same probability,
        # even on a grid. Existing samples stay fixed between re-observations.
        limit = self.PREVIEW_LIMIT
        if self._size <= limit:
            return
        if self._kernels and len(self._kernels) > 6:
            if self._reservoir is None:
                self._reservoir = np.empty_like(self._rows[:limit])
                self._order = np.empty(self.capacity, np.int32)
                self._reverse = np.empty_like(self._order)
            if self._has_observations and self._sight is None:
                self._sight = np.zeros(limit, np.uint32)
            draws = self._rng.random(self._size - max(start, limit))
            self._kernels[7](
                self._rows.ctypes.data,
                self._observed.ctypes.data,
                None if self._defer_preview else self._reservoir.ctypes.data,
                None if self._sight is None else self._sight.ctypes.data,
                self._order.ctypes.data,
                self._reverse.ctypes.data,
                limit,
                start,
                self._size,
                changed.ctypes.data,
                len(changed),
                draws.ctypes.data,
            )
            return
        # Update only touched directions instead of gathering 400k random
        # entries from the entire map on every preview.
        if self._has_observations and self._sight is None:
            self._sight = (
                self._observed[:limit].copy()
                if self._reservoir is None
                else np.zeros(limit, np.uint32)
            )
        if self._reservoir is None:
            self._reservoir = self._rows[:limit].copy()
            # Keep the hidden rows after the visible ones in a permutation.
            # Deleting a visible row can then draw a replacement in O(1).
            self._order = np.empty(self.capacity, np.int32)
            self._reverse = np.empty_like(self._order)
            self._order[:limit] = self._reverse[:limit] = np.arange(
                limit, dtype=np.int32
            )
        elif len(changed):
            slots = self._reverse[changed]
            shown = slots < limit
            self._update_slots(slots[shown], changed[shown])
        new = np.arange(max(start, limit), self._size, dtype=np.int32)
        if not len(new):
            return
        self._order[new] = self._reverse[new] = new
        slots = (self._rng.random(len(new)) * (new + 1)).astype(np.int32)
        keep = slots < limit
        slots = slots[keep]
        previous = self._order[slots]
        # A later insert supersedes an earlier replacement of the same slot.
        np.maximum.at(self._order, slots, new[keep])
        ids = self._order[slots]
        self._order[ids] = previous
        self._reverse[previous] = ids
        self._reverse[ids] = slots
        self._update_slots(slots, ids)

    @staticmethod
    def _tail_moves(removed, size):
        # Fill holes below the new end with surviving entries from the tail.
        holes = removed[removed < size]
        keep = np.ones(len(removed), bool)
        keep[removed[removed >= size] - size] = False
        return holes, np.flatnonzero(keep).astype(np.int32) + size

    def _prune_preview(self, removed, holes, donors):
        limit = self.PREVIEW_LIMIT
        if self._size <= limit:
            self._reservoir = self._sight = self._order = self._reverse = None
            return
        order, reverse = self._order, self._reverse
        dst, src = self._tail_moves(reverse[removed], self._size)
        order[reverse[donors]] = holes
        reverse[holes] = reverse[donors]
        order[dst] = order[src]
        reverse[order[dst]] = dst

        # Preserve all surviving samples. Uniformly refill lost visible slots
        # from their provisional replacements and all remaining hidden rows.
        lost = dst[dst < limit]
        if len(lost):
            hidden = self._size - limit
            choices = self._rng.choice(hidden + len(lost), len(lost), replace=False)
            swap = np.ones(len(lost), bool)
            swap[choices[choices >= hidden] - hidden] = False
            a, b = lost[swap], limit + choices[choices < hidden]
            order[a], order[b] = order[b], order[a]
            reverse[order[a]], reverse[order[b]] = a, b
            self._update_slots(lost, order[lost])

    def _erase(self, removed):
        removed = np.ascontiguousarray(removed, dtype=np.int32)
        if (
            removed.ndim != 1
            or np.any(removed < 0)
            or np.any(removed >= self._size)
            or (
                np.any(removed[1:] <= removed[:-1])
                and len(np.unique(removed)) != len(removed)
            )
        ):
            raise ValueError("invalid map removal indices")
        size = self._size - len(removed)
        holes, donors = self._tail_moves(removed, size)
        if self._kernels and len(self._kernels) > 6:
            result = self._kernels[6](
                self._rows.ctypes.data,
                self._codes.ctypes.data,
                self._observed.ctypes.data if self._has_observations else None,
                self._table.ctypes.data,
                len(self._table) - 1,
                self._size,
                removed.ctypes.data,
                len(removed),
                holes.ctypes.data,
                donors.ctypes.data,
                len(holes),
            )
            if result:
                raise RuntimeError("voxel table invariant violated")
        else:
            self._numpy_erase(removed, holes, donors, size)
        if self._groups is not None:
            self._groups[holes] = self._groups[donors]
        if self._carver:
            self._carver.touch(0, 0, holes)
        self._touch_mirror(0, 0, holes)
        self._size = size
        if self._reservoir is not None:
            self._prune_preview(removed, holes, donors)
        return holes, donors

    def _numpy_erase(self, removed, holes, donors, size):
        slots = self._locate(self._codes[removed])
        self._table[self._locate(self._codes[donors])] = holes + 1
        self._table[slots] = 0
        self._rows[holes] = self._rows[donors]
        self._codes[holes] = self._codes[donors]
        if self._has_observations:
            self._observed[holes] = self._observed[donors]
            self._observed[size : self._size] = 0
        # Each hole can break a linear probe chain. Reinsert only the suffix
        # after it, stopping as soon as a slot was already cleared.
        spill = []
        while len(slots):
            slots = (slots + 1) & (len(self._table) - 1)
            entries = self._table[slots]
            occupied = entries > 0
            slots = slots[occupied]
            if len(slots):
                spill.append(entries[occupied])
                self._table[slots] = 0
        if spill:
            entries = np.concatenate(spill)
            self._table[self._locate(self._codes[entries - 1])] = entries

    @staticmethod
    def _free_space(frame):
        # Require the centre and at least six neighbours. A couple of sparse
        # holes may be skipped, but AI fills (96) never contribute evidence.
        def box(a, op):
            cols = op(op(a[:, :-2], a[:, 1:-1]), a[:, 2:])
            return op(op(cols[:-2], cols[1:-1]), cols[2:])

        d = frame.depth
        valid = (d >= 200) & (d <= 8000)
        if frame.confidence is not None:
            valid &= frame.confidence >= 110
        near = box(np.where(valid, d, 65535), np.minimum).astype("f")
        far = box(np.where(valid, d, 0), np.maximum)
        safe = valid[1:-1, 1:-1] & (box(valid.astype(np.uint8), np.add) >= 7)
        safe &= far - near < 25 + 0.03 * near
        # Keep the nearest reliable depth, including a background outside the
        # acquisition range. Only in-range map points can be removed.
        free = np.zeros(d.shape, "f")
        free[1:-1, 1:-1] = np.where(safe, near, 0)
        return free

    @staticmethod
    def _numpy_votes(rows, votes, free, camera, sphere, far):
        fx, fy, cx, cy = camera[:4]
        r = camera[7:].reshape(3, 3)
        x, y, z = (rows[:, :3] - camera[4:7]).T
        depth = -(x * r[0, 2] + y * r[1, 2] + z * r[2, 2])
        visible = (depth >= 0.2) & (depth <= far)
        if sphere is not None:
            a, b, c = (rows[:, :3] - sphere[:3]).T
            visible &= a * a + b * b + c * c <= sphere[3] * sphere[3]
        depth[~visible] = 1
        u = cx + fx * (x * r[0, 0] + y * r[1, 0] + z * r[2, 0]) / depth + 0.5
        v = cy - fy * (x * r[0, 1] + y * r[1, 1] + z * r[2, 1]) / depth + 0.5
        h, w = free.shape
        ids = np.flatnonzero(visible & (u >= 1) & (u < w - 1) & (v >= 1) & (v < h - 1))
        bound = free[v[ids].astype(np.int32), u[ids].astype(np.int32)]
        valid = bound > 20 + 1019 * depth[ids]
        ids = ids[valid]
        clear = bound[valid] > 55 + 1025 * depth[ids]
        previous = votes[ids]
        large = np.where(clear, np.minimum(5, (previous >> 4) + 1), 0)
        streak = np.minimum(15, (previous & 15) + 1)
        stable = rows[ids, 7] >= 3
        votes.fill(0)
        confirmed = (large >= np.where(stable, 5, 3)) | (
            streak >= np.where(stable, 12, 8)
        )
        votes[ids] = np.where(confirmed, 255, (large << 4) | streak)
        return len(ids)

    live_radius = 0.0

    def queue_reconcile(self, frame, region=None, far=8.0):
        """Run GPU work in parallel with depth inference and CPU preparation."""
        if (
            not self._carver
            or not self._size
            or frame.depth is None
            or min(frame.depth.shape) < 3
        ):
            return None
        stamp = frame.depth_time or frame.time
        if stamp <= self._stamp:
            return None
        if stamp - self._stamp > 500_000_000:
            self.break_streak()
        try:
            return self._carver.submit(self.data, frame, region, far, self.live_radius)
        except Exception:
            logging.getLogger(__name__).exception(
                "GPU rescan dispatch failed, using CPU"
            )
            self._fallback_cleanup()
            return None

    def _fallback_cleanup(self):
        self.close()
        self.break_streak()

    def reconcile(self, frame, region=None, far=8.0, *, ticket=None):
        """Delete only a repeatedly confirmed contradiction along the measured ray."""
        if not self._size or frame.depth is None or min(frame.depth.shape) < 3:
            self.break_streak()
            return 0
        stamp = frame.depth_time or frame.time
        if stamp <= self._stamp:
            return 0
        if ticket is None and stamp - self._stamp > 500_000_000:
            self.break_streak()
        sphere = None
        if region is not None:
            sphere = np.array(region, "f", order="C")
            if sphere.shape != (4,) or not np.isfinite(sphere).all() or sphere[3] < 0:
                raise ValueError("invalid region")
        if self._carver and ticket is None:
            ticket = self.queue_reconcile(frame, region, far)
        self._stamp = stamp
        if self._carver and ticket is not None:
            try:
                ids, distant = self._carver.collect(ticket, self.REMOVE_LIMIT)
            except Exception:
                logging.getLogger(__name__).exception(
                    "GPU rescan readback failed, using CPU"
                )
                self._fallback_cleanup()
            else:
                if len(distant):
                    self._expire(distant, ids)
                elif len(ids):
                    self._erase(ids)
                return len(ids)
        if self.live_radius:
            self.prune(frame.translation)
            if not self._size:
                return 0
        camera = np.concatenate(
            (
                frame.kd.reshape(4),
                frame.translation.reshape(3),
                frame.rotation.reshape(9),
            )
        ).astype("f")
        free = self._free_space(frame)
        # Freeze the sweep end. Appending points between checks must never
        # keep the cursor chasing an ever-growing tail of new observations.
        start = self._cursor
        if self._size <= self.CHECK_LIMIT and self._passes and not start:
            self._votes[self._stop : self._size] = 0
            self._stop = self._sweep_end = self._size
        elif not self._passes:
            if start == 0:
                self._sweep_end = self._size
            self._stop = min(self._size, self._sweep_end, start + self.CHECK_LIMIT)
            self._votes.fill(0)
        rows = self._rows[start : self._stop]
        # Also keep the native output buffer bounded if the window setting
        # was enlarged on a live map.
        if len(rows) > len(self._votes):
            self._votes = np.zeros(len(rows), np.uint8)
            self._passes = 0
        votes = self._votes[: len(rows)]
        if self._kernels and self._kernels[2]:
            conflicts = self._kernels[2](
                rows.ctypes.data,
                len(rows),
                votes.ctypes.data,
                free.ctypes.data,
                free.shape[1],
                free.shape[0],
                camera.ctypes.data,
                None if sphere is None else sphere.ctypes.data,
                far,
            )
        else:
            conflicts = self._numpy_votes(rows, votes, free, camera, sphere, far)
        dropped = 0
        if conflicts and self._passes >= 2:
            ids = np.flatnonzero(votes == 255)[: self.REMOVE_LIMIT]
            if len(ids):
                self._erase(ids.astype(np.int32) + start)
                dropped = len(ids)
                votes[ids] = 0
                self._stop = min(self._stop, self._size)
        # Stay on a conflicting window for consecutive checks, but do not
        # let changing foreground starve the rest of the map.
        self._passes = min(self._passes + 1, 12)
        rotate = self._passes == 12 and (start > 0 or self._size > self.CHECK_LIMIT)
        if conflicts == dropped or rotate or self._stop <= start:
            self._cursor = (
                self._stop if self._stop < min(self._size, self._sweep_end) else 0
            )
            self._passes = 0
        return dropped

    def _reduce(self, samples, rebuilding):
        coord = np.floor(samples[:, :3] / self.voxel).astype(np.int64)
        if coord.min() < -(1 << 20) or coord.max() >= (1 << 20):
            raise ValueError("position outside voxel index range")
        codes = (coord[:, 0] << 42) + (coord[:, 1] << 21) + coord[:, 2]
        keys, inv = np.unique(codes, return_inverse=True)
        if len(keys) == len(samples):
            mean = np.empty_like(samples)
            mean[inv] = samples
        else:
            weights = samples[:, 7]
            sums = np.bincount(inv, weights)
            mean = np.empty((len(keys), 11), "f")
            for k in (0, 1, 2, 3, 4, 5, 6, 8, 9, 10):
                mean[:, k] = np.bincount(inv, samples[:, k] * weights) / sums
            mean[:, 7] = sums
        # Count at most one observation per frame per voxel; retain accumulated
        # confidence when old voxels are merged to free space.
        mean[:, 7] = np.minimum(mean[:, 7], 20 if rebuilding else 1)
        mean[:, 6] = np.maximum(mean[:, 6], self.voxel * 0.6)
        return keys, mean, codes

    def _locate(self, keys):
        # Hash the full 63-bit voxel code, not just its low Z coordinate.
        h = keys.view(np.uint64)
        h = (h ^ (h >> 30)) * np.uint64(0xBF58476D1CE4E5B9)
        h = (h ^ (h >> 27)) * np.uint64(0x94D049BB133111EB)
        mask = len(self._table) - 1
        slots = ((h ^ (h >> 31)) & mask).astype(np.int32)
        pending = np.arange(len(keys), dtype=np.int32)
        while len(pending):
            slot = slots[pending]
            entries = self._table[slot]
            empty = entries == 0
            won = empty.copy()
            if empty.any():
                vacant = slot[empty]
                claim = -1 - pending[empty]
                self._table[vacant] = claim
                # One winner per vacant slot. All others probe again.
                won[empty] = self._table[vacant] == claim
            occupied = entries > 0
            if occupied.any():
                won[occupied] = (
                    self._codes[entries[occupied] - 1] == keys[pending[occupied]]
                )
            pending = pending[~won]
            slots[pending] = (slots[pending] + 1) & mask
        return slots

    def _compact(self, samples, eye):
        # Compact only on actual overflow, never on repeated frames.
        if self._pending is not None:
            self._flush_pending(eye)
            self._pending = np.zeros(self.capacity, bool)
        prior = self.data
        directions = self.observed if self._has_observations else None
        self.voxel *= 1.5
        self._defer_preview = bool(self._kernels and len(self._kernels) > 6)
        self._reset(reuse=True)
        source_group, self._group = self._group, 0
        # The output cannot exceed the number of input rows consumed.
        # Save only the chunks that could overlap their destination. Once
        # enough cells have merged, read subsequent chunks directly in place.
        chunk = 65_536
        scratch = np.empty_like(prior[:chunk])
        try:
            for i in range(0, len(prior), chunk):
                segment = slice(i, i + chunk)
                block = prior[segment]
                end = self._size + len(block)
                if end > i:
                    scratch[: len(block)] = block
                    block = scratch[: len(block)]
                inherited = None
                if directions is not None:
                    inherited = directions[segment]
                    if end > i:
                        inherited = inherited.copy()
                    self._observed[self._size : end] = 0
                self._batch(block, rebuilding=True, inherited=inherited)
            if directions is not None:
                self._observed[self._size : len(prior)] = 0
            if self._size <= self.PREVIEW_LIMIT:
                self._reservoir = self._sight = self._order = self._reverse = None
            elif self._defer_preview:
                self._update_slots(None, self._order[: self.PREVIEW_LIMIT])
        finally:
            self._defer_preview = False
            self._group = source_group
        del prior, directions
        self._batch(samples, eye=eye)

    def _batch(self, samples, rebuilding=False, eye=None, inherited=None):
        if self._kernels is not None:
            self._native_batch(samples, rebuilding, eye, inherited)
            return
        keys, mean, codes = self._reduce(samples, rebuilding)
        slots = self._locate(keys)
        rows = self._table[slots]
        unseen = rows < 0
        additions = np.flatnonzero(unseen)
        start = self._size
        if start + len(additions) > self.capacity:
            if not rebuilding and self.capacity >= 10_000 and self.voxel < 0.07:
                # Roll back all reservations before a subclass evicts rows
                # from this same table instead of replacing the entire map.
                self._table[slots[additions]] = 0
                if self.live_radius:
                    self._compact_live(
                        samples, eye, codes, np.argsort(codes, kind="stable")
                    )
                else:
                    self._compact(samples, eye)
                return
            # Removing a reserved slot in a probe chain could hide another
            # insertion. Retry only the accepted subset after clearing all.
            self._table[slots[additions]] = 0
            additions = additions[: self.capacity - start]
            if len(additions):
                slots[additions] = self._locate(keys[additions])
        changed = rows[~unseen] - 1
        if len(changed):
            old = self._rows[changed]
            new = mean[~unseen]
            total = old[:, 7] + new[:, 7]
            old += (new - old) * (new[:, 7] / total)[:, None]
            old[:, 7] = total.clip(max=20)
            self._rows[changed] = old
        if len(additions):
            self._size += len(additions)
            self._rows[start : self._size] = mean[additions]
            self._codes[start : self._size] = keys[additions]
            self._table[slots[additions]] = np.arange(
                start + 1, self._size + 1, dtype=np.int32
            )
        if inherited is not None:
            self._inherit(
                inherited,
                codes,
                np.argsort(codes, kind="stable"),
                self._table[slots] - 1,
            )
        self._finish_batch(start, changed, eye)

    def integrate(self, samples, eye=None, *, group=0):
        if not len(samples):
            return
        if eye is not None:
            eye = np.array(eye, dtype="f", order="C")
            if eye.shape != (3,) or not np.isfinite(eye).all():
                raise ValueError("expected a finite camera position")
        samples = np.require(samples, dtype="f", requirements=["A", "C"])
        if samples.ndim != 2 or samples.shape[1] != 11:
            raise ValueError("expected N x 11 points")
        if np.may_share_memory(samples, self._rows):
            samples = samples.copy()
        if self._kernels is None:
            valid = np.isfinite(samples).all(axis=1) & (samples[:, 7] > 0)
            if not valid.all():
                samples = samples[valid]
        # Reduce a camera frame together so repeated pixels only vote once.
        if group and self._groups is None:
            self._groups = np.zeros(self.capacity, np.uint32)
        self._group = group
        chunk = self.capacity
        if eye is not None and len(samples) > chunk:
            self._pending = np.zeros(chunk, bool)
        try:
            for i in range(0, len(samples), chunk):
                self._batch(samples[i : i + chunk], eye=eye)
        finally:
            if self._pending is not None:
                self._flush_pending(eye)
            self._group = 0

    def realign(self, correction, *, max_rows=180_000):
        """Reindex retained rows belonging to verified recent keyframe groups."""
        if self._groups is None:
            return 0, 0
        owners = self._groups[: self._size]
        active = np.flatnonzero(
            (owners > correction.first) & (owners <= correction.last)
        )
        if not len(active) or len(active) > max_rows:
            return 0, 0
        from .visibility import decode, encode

        order = np.argsort(owners[active], kind="stable")
        ids = active[order]
        groups, starts = np.unique(owners[ids], return_index=True)
        rows, directions = self.data[ids], self.observed[ids]
        slices = list(zip(starts, np.r_[starts[1:], len(ids)]))
        for group, (start, stop) in zip(groups, slices):
            rotation, offset = correction.transform(int(group))
            rows[start:stop, :3] = rows[start:stop, :3] @ rotation.T + offset
            rows[start:stop, 8:11] = rows[start:stop, 8:11] @ rotation.T
            sight = directions[start:stop]
            a = encode(decode(sight) @ rotation.T)
            b = encode(decode(sight >> 16) @ rotation.T)
            directions[start:stop] = a | (b << 16)
        # Validate all transformed inputs before changing the live hash table.
        if not np.isfinite(rows).all() or np.any(
            np.abs(rows[:, :3]) >= self.voxel * 1048574
        ):
            return 0, 0
        before = self._size
        self._erase(active)
        try:
            for group, (start, stop) in zip(groups, slices):
                self._group = int(group)
                self._batch(
                    rows[start:stop], rebuilding=True, inherited=directions[start:stop]
                )
        finally:
            self._group = 0
        return len(ids), before - self._size
