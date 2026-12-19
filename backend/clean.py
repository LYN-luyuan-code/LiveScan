"""Spatial filtering and multi-view surface association on a GL worker thread."""

import logging
import math
import os
from dataclasses import replace
from pathlib import Path

import numpy as np

from . import native
from .fusion import project
from .precision import PROFILES
from .temporal import DepthWindow
from .visibility import with_observations

HERE = Path(__file__).resolve().parent
LOG = logging.getLogger(__name__)
_select = native._kernel(
    "region_indices", [native.ptr, native.integer, native.ptr, native.ptr]
)


def selected(data, region, limit=None, observed=None):
    """A non-destructive selection for both live preview and PLY."""
    if (
        _select
        and data.dtype == np.float32
        and data.flags.c_contiguous
        and data.shape[1:] == (11,)
        and len(data) <= 4_000_000
    ):
        ids = np.empty(len(data), np.int32)
        sphere = np.ascontiguousarray(region, "f").reshape(4)
        size = _select(data.ctypes.data, len(data), sphere.ctypes.data, ids.ctypes.data)
        ids = ids[:size]
    else:
        ids = np.flatnonzero(within(data[:, :3], region))
        size = len(ids)
    if limit and size > limit:
        ids = ids[np.linspace(0, size - 1, limit, dtype=np.intp)]
    sample = data[ids]
    if limit and size > limit:
        sample[:, 6] *= np.sqrt(size / limit)
    if observed is not None:
        sample = with_observations(sample, observed[ids])
    return size, sample


def projection(frame):
    """Map world xyz1 to depth pixel homogeneous coordinates (uZ,vZ,Z)."""
    fx, fy, cx, cy = frame.kd
    m = np.eye(4, dtype="f")
    m[:3, :3] = (
        np.array([[fx, 0, -cx], [0, -fy, -cy], [0, 0, -1]], "f") @ frame.rotation.T
    )
    m[:3, 3] = -m[:3, :3] @ frame.translation
    return np.ascontiguousarray(m.T)


class Archive:
    """Two adjacent observations and up to three overlapping past viewpoints."""

    def __init__(self, shape):
        self.shape = shape
        # Bound the total VRAM for all retained world point images.
        self.count = max(7, min(96, 96 * 1024**2 // (16 * math.prod(shape))))
        self.transforms = np.empty((self.count, 4, 4), "f")
        self.position = np.empty((self.count, 3), "f")
        self.direction = np.empty_like(self.position)
        self.recent = []
        self.anchors = []
        self.free = list(range(self.count))
        self.frame = 0

    def select(self, f):
        self.frame += 1
        anchors = np.asarray(self.anchors, dtype=np.intp)
        pos, axis = self.position[anchors], self.direction[anchors]

        # Translation and forward direction matter more than handheld roll.
        def distances(p, forward):
            return np.linalg.norm(pos - p, axis=1) + 0.9 * np.linalg.norm(
                axis - forward, axis=1
            )

        costs = distances(f.translation, f.rotation[:, 2])
        refs = self.recent[:2] + [
            int(anchors[i])
            for i in np.argsort(costs, kind="stable")[:3]
            if costs[i] < 1.5
        ]
        # Allocate a slot distinct from every input, including a pending predecessor.
        dst = self.free.pop()
        self.position[dst] = f.translation
        self.direction[dst] = f.rotation[:, 2]
        self.transforms[dst] = projection(f)
        if len(self.recent) >= 2:
            old = self.recent.pop()
            novel = np.all(distances(self.position[old], self.direction[old]) > 0.14)
            # Skip the first two partial warm-up frames. A nearly empty first
            # observation must not monopolize a stationary camera's reference.
            if novel and self.frame > 4:
                self.anchors.append(old)
            else:
                self.free.append(old)
        self.recent.insert(0, dst)
        if not self.free:
            self.free.append(self.anchors.pop(0))
        # In both association paths only the first two references vote.
        # Anchors can stabilize coordinates but must never validate a surface.
        return dst, refs


def within(xyz, region):
    delta = xyz - np.asarray(region[:3], "f")
    return np.einsum("...i,...i->...", delta, delta) <= region[3] ** 2


def spatial(f, far):
    """NumPy fallback for the discontinuity-aware depth filter."""
    z = f.depth.astype("f")
    c = f.confidence if f.confidence is not None else np.full(z.shape, 130, "u1")
    reliable = (z >= 200) & (z <= 8000) & (c >= 96)
    h, w = z.shape
    radius = 2 if f.mode == "raw" else 1
    padded = np.pad(np.where(reliable, z, 0), radius)
    count = np.zeros_like(z, "u1")
    jumps = count.copy()
    total = np.full_like(z, 2.0)
    sums = 2 * z
    tolerance = 10.0 + 0.014 * z
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == 0 and dy == 0:
                continue
            x, y = dx + radius, dy + radius
            patch = padded[y : y + h, x : x + w]
            diff = np.abs(patch - z)
            if abs(dx) + abs(dy) == 1:
                jumps += (patch > 0) & (diff > 2.2 * tolerance)
            close = (patch > 0) & (diff <= tolerance)
            count += close
            wt = np.where(
                close, (1 - 0.65 * diff / tolerance) / (1 + 0.45 * (dx**2 + dy**2)), 0
            )
            total += wt
            sums += wt * patch
    ok = (
        reliable
        & (z <= far * 1000)
        & np.where(c >= 160, (count >= 2) & (jumps <= 1), (count >= 4) & (jumps == 0))
    )
    clean = np.where(ok, np.rint(sums / total), 0).astype("<u2")
    return replace(f, depth=clean, confidence=c)


class SurfaceFilter:
    def __init__(self, gpu=True):
        self.ctx = None
        self.archive = None
        self.buffers = []
        self.texture = None
        self.staging = None
        self.window = None
        self.history = {}
        self.surfel_matcher = None
        self.profile = PROFILES["balanced"]
        if (
            gpu
            and os.getenv("RGSCAN_NUMPY") != "1"
            and os.getenv("RGSCAN_CPU_FILTER") != "1"
        ):
            import moderngl as gl

            try:
                self.ctx = gl.create_standalone_context(require=430)
                self.spatial = self.ctx.compute_shader(
                    (HERE / "depth_filter.glsl").read_text()
                )
                self.temporal = self.ctx.compute_shader(
                    (HERE / "temporal.glsl").read_text()
                )
                self.associate = self.ctx.compute_shader(
                    (HERE / "associate.glsl").read_text()
                )
            except Exception:
                LOG.exception("Depth compute unavailable. Falling back to NumPy")
                self.close()

    def close(self):
        self.reset()
        if self.surfel_matcher:
            self.surfel_matcher.close()
            self.surfel_matcher = None
        if self.ctx:
            self.ctx.release()
            self.ctx = None

    def reset(self):
        self.history.clear()
        if self.surfel_matcher:
            self.surfel_matcher.reset()
        if self.window:
            self.window.close()
            self.window = None
        self.archive = None
        for buf in self.buffers:
            buf.release()
        self.buffers = []
        if self.texture:
            self.texture.release()
        self.texture = None
        if self.staging:
            self.staging.release()
        self.staging = None

    def associate_map(self, cloud, samples, frame, region, *, guard=False):
        rows = cloud.data
        if (not guard and os.getenv("RGSCAN_NO_SURFEL") == "1") or not len(rows):
            return samples, 0
        if self.surfel_matcher is None:
            from .surfel_match import SurfelMatcher

            self.surfel_matcher = SurfelMatcher(self.ctx)
        return self.surfel_matcher.apply(
            rows,
            samples,
            frame,
            cloud.voxel,
            region,
            cloud.live_radius,
            cloud=cloud,
            guard=guard,
        )

    def apply(
        self,
        f,
        far=5.0,
        region=None,
        spacing=0.008,
        *,
        live_radius=0.0,
        profile=PROFILES["balanced"],
    ):
        if self.profile != profile:
            self.reset()
            self.profile = profile
        if f.depth is None:
            return f, np.empty((0, 11), "f"), {"filtered": 0, "merged": 0, "pending": 0}
        if self.ctx:
            try:
                return self._apply(f, far, region, spacing, live_radius)
            except Exception:
                LOG.exception("Depth compute failed. Falling back to NumPy")
                self.close()
        return self._apply(f, far, region, spacing, live_radius)

    def _apply(self, f, far, region, spacing, live_radius):
        if self.archive is None or self.archive.shape != f.depth.shape:
            self.reset()
            self.archive = Archive(f.depth.shape)
            if self.profile.history:
                self.window = DepthWindow(self.profile.history, f.depth.shape, self.ctx)
        step = math.ceil(f.depth.size / self.profile.samples)
        phase = self.archive.frame % step
        dst, refs = self.archive.select(f)
        if self.ctx:
            clean, samples, merged, pending = self.compute(
                f, far, region, spacing, step, phase, dst, refs, live_radius
            )
        else:
            clean, samples, merged, pending = self.numpy(
                f, far, region, spacing, dst, refs, live_radius
            )
        count = (
            (f.depth.size + step - 1) // step
            if self.ctx
            else min(f.depth.size, self.profile.samples)
        )
        if (
            self.profile.warmup >= self.archive.frame
            and f.depth_time - self.window.start < 450_000_000
        ):
            # Build the reprojection history before committing the first
            # fine voxels. Never delay capture or wait for a future frame.
            pending = int(pending) + len(samples)
            merged = 0
            samples = samples[:0]
        return (
            clean,
            samples,
            {
                "merged": int(merged),
                "pending": int(pending),
                "filtered": max(0, count - len(samples) - int(pending)),
            },
        )

    def compute(self, f, far, region, spacing, step, phase, dst, refs, live_radius):
        h, w = f.depth.shape
        n = h * w
        rows = (n + step - 1) // step
        ctx = self.ctx
        if not self.buffers:
            for binding, size in enumerate(
                [
                    4 * n,
                    4 * n,
                    16 * n * self.archive.count,
                    44 * min(n, self.profile.samples),
                    8,
                ]
            ):
                buf = ctx.buffer(reserve=size, dynamic=binding == 0)
                self.buffers.append(buf)
                buf.bind_to_storage_buffer(binding)
            self.staging = ctx.buffer(
                reserve=4 * n + 44 * min(n, self.profile.samples) + 8
            )
        size = (f.rgb.shape[1], f.rgb.shape[0])
        if self.texture is None or self.texture.size != size:
            if self.texture:
                self.texture.release()
            self.texture = ctx.texture(size, 3, alignment=1)
        self.texture.write(np.ascontiguousarray(f.rgb), alignment=1)
        self.texture.use(0)
        raw = f.depth.astype("u4", order="C")
        raw |= (
            np.uint32(130 << 16)
            if f.confidence is None
            else f.confidence.astype("u4") << 16
        )
        self.buffers[0].write(raw)
        p = self.spatial
        p["dims"].value = (w, h)
        p["farMM"].value = round(far * 1000)
        p["sparse"].value = f.mode == "raw"
        p.run((n + 255) // 256)
        ctx.memory_barrier()
        if self.window:
            self.window.compute(
                self.temporal, ctx, f, self.archive.transforms[dst], self.buffers[0]
            )
        p = self.associate
        for name, val in {
            "dims": (w, h),
            "kd": tuple(f.kd),
            "kr": tuple(f.kr),
            "eye": tuple(f.translation),
            "liveRadius": live_radius,
            "dst": dst,
            "refCount": len(refs),
            "region": region or (0.0, 0.0, 0.0, 0.0),
            "spacing": spacing,
            "color": 0,
            "stridePx": step,
            "phase": phase,
            "bootstrap": not refs,
            "depthOnly": f.confidence is None,
            "detail": bool(self.window),
        }.items():
            p[name].value = val
        p["rotation"].write(np.ascontiguousarray(f.rotation.T, "f"))
        matrices = np.zeros((5, 4, 4), "f")
        for j, k in enumerate(refs):
            matrices[j] = self.archive.transforms[k]
        p["reproj"].write(matrices)
        p["slots"].write(np.array(refs + [0] * (5 - len(refs)), np.int32))
        p.run((n + 255) // 256)
        ctx.memory_barrier()
        # Read only a staging allocation. Reading the shader's destination
        # directly can make the driver migrate it to slow host-visible memory.
        ctx.copy_buffer(self.staging, self.buffers[1], size=4 * n)
        ctx.copy_buffer(
            self.staging, self.buffers[3], size=rows * 44, write_offset=4 * n
        )
        ctx.copy_buffer(
            self.staging, self.buffers[4], size=8, write_offset=4 * n + rows * 44
        )
        buf = self.staging.read(4 * n + 44 * rows + 8)
        pixels = np.frombuffer(buf, "u4", n).reshape(h, w)
        clean = replace(f, depth=pixels.astype("<u2"))
        points = np.frombuffer(buf, "f", rows * 11, 4 * n).reshape(-1, 11)
        merged, pending = np.frombuffer(buf, "u4", 2, 4 * n + rows * 44)
        valid = points[:, 7] > 0
        return clean, points if valid.all() else points[valid], merged, pending

    def numpy(self, f, far, region, spacing, dst, refs, live_radius):
        clean = spatial(f, far)
        if self.window:
            clean = self.window.numpy(clean, self.archive.transforms[dst])
        # A sparse CPU history must see the same pixels twice before changing phase.
        samples = project(
            clean, limit=self.profile.samples, phase=(self.archive.frame - 1) // 2
        )
        h, w = clean.depth.shape
        record = np.zeros((h, w, 4), "f")
        self.history[dst] = record
        if region:
            samples = samples[within(samples[:, :3], region)]
        if live_radius:
            samples = samples[within(samples[:, :3], (*f.translation, live_radius))]
        if not len(samples):
            return clean, samples, 0, 0
        xyz = samples[:, :3]
        local = (xyz - f.translation) @ f.rotation
        z = -local[:, 2]
        uv = np.rint(local[:, :2] / z[:, None] * [f.kd[0], -f.kd[1]] + f.kd[2:]).astype(
            int
        )
        d = (xyz - f.translation) / z[:, None]
        den = np.einsum("ij,ij->i", d, d)
        tolerance = np.minimum(0.085, 0.012 + 0.016 * z)
        best = np.zeros_like(xyz)
        rank = np.full(len(z), 100.0, "f")
        tangent = rank.copy()
        delta = np.zeros_like(rank)
        runs = delta.copy()
        support = np.zeros(len(z), bool)
        confirmed = support.copy()
        conflict = support.copy()
        layer = support.copy()
        for j, i in enumerate(refs):
            m = self.archive.transforms[i]
            q = xyz @ m[:3, :3] + m[3, :3]
            u, v = np.rint(q[:, :2] / np.maximum(0.1, q[:, 2:])).astype(int).T
            inside = (q[:, 2] > 0.1) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
            prev = self.history[i][v.clip(0, h - 1), u.clip(0, w - 1)]
            state = prev[:, 3]
            inside &= state != 0 if j < 2 else state > 0
            diff = prev[:, :3] - xyz
            a = diff @ (-f.rotation[:, 2])
            along = np.einsum("ij,ij->i", diff, d) / den
            b = np.linalg.norm(diff - d * along[:, None], axis=1)
            err = np.abs(a)
            if j < 2:
                different = inside & (err > tolerance)
                if j == 0:
                    interrupted = different
                mismatch = different & (state > 0)
                conflict |= mismatch
                layer |= mismatch & (err < tolerance * 2.5)
            ok = (
                inside
                & (err <= tolerance)
                & (b <= np.maximum(2 * spacing, 1.45 * z / min(f.kd[:2])))
            )
            if j < 2:
                if j == 1:
                    # Bridge one missing depth, never a contradiction. A brief
                    # unconfirmed occluder may only uncover an established point.
                    ok &= ~(conflict | (interrupted & (state < 0)))
                confirmed |= ok & (state > 0)
                runs = np.where(ok, np.maximum(runs, abs(state)), runs)
            score = b + err * 0.03 + np.where(state < 0, 0.12, 0)
            if j >= 2:
                score -= spacing * 0.35
            take = ok & (score < rank)
            best[take] = prev[take, :3]
            rank[take] = score[take]
            tangent[take] = b[take]
            delta[take] = a[take]
            support[take] = state[take] > 0
        trusted = (samples[:, 7] >= 160 / 255) | (f.confidence is None)
        # Match quality (including old anchors) only chooses the location.
        # Do not count an old frame as either a new vote or a permanent veto.
        accept = confirmed | np.where(
            conflict, (runs >= 2) & ~layer, (runs >= 1) | (trusted & (not refs))
        )
        snap = (
            accept
            & support
            & (tangent <= np.maximum(spacing * 0.82, 0.72 * z / min(f.kd[:2])))
        )
        if self.window:
            # Do not freeze the depth of the first sighting. Allow the
            # independent multi-view estimates to refine its position.
            snap &= (tangent <= 0.7 * spacing) & (abs(delta) <= 0.25 * spacing)
            correction = 0.15 * delta
            stride = max(1.0, np.count_nonzero(clean.depth) / self.profile.samples)
            samples[:, 6] = np.clip(
                0.72 * z * np.sqrt(stride) / min(f.kd[:2]),
                min(0.004, spacing * 0.6),
                0.045,
            )
        else:
            correction = delta * np.where(support, 1.0, 0.5)
        xyz[snap] = best[snap]
        change = accept & ~snap
        xyz[change] += d[change] * correction[change, None]
        if region:
            accept &= within(xyz, region)
        if live_radius:
            accept &= within(xyz, (*f.translation, live_radius))
        rec = record.reshape(-1, 4)
        idx = uv[:, 1] * w + uv[:, 0]
        rec[idx, :3] = xyz
        rec[idx, 3] = np.where(
            accept, np.minimum(8, runs + 1), -np.minimum(3, runs + 1)
        )
        return clean, samples[accept], np.sum(support & accept), np.sum(~accept)
