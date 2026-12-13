"""Short, non-recursive multi-view depth integration for detail modes."""

from dataclasses import replace

import numpy as np


class DepthWindow:
    def __init__(self, count, shape, ctx):
        self.size = count + 1
        self.next = 0
        self.start = None
        self.recent = []
        self.saved = {}
        self.buffer = (
            ctx.buffer(reserve=4 * self.size * int(np.prod(shape))) if ctx else None
        )

    def close(self):
        if self.buffer is not None:
            self.buffer.release()

    def select(self, f, matrix):
        """Compose inverse current and previous projection in row-vector order."""
        stamp = f.depth_time
        if self.start is None:
            self.start = stamp
        inv = np.linalg.inv(matrix.astype(np.float64))
        dst = self.next
        self.next = (dst + 1) % self.size
        views = []
        for slot, ts, prior, pos, axis in self.recent:
            if not 0 < stamp - ts <= 800_000_000:
                continue
            if (
                np.linalg.norm(pos - f.translation) > 0.40
                or axis @ f.rotation[:, 2] < 0.90
            ):
                continue
            views.append((slot, (inv @ prior).astype("f")))
        self.recent.insert(
            0,
            (dst, stamp, matrix.copy(), f.translation.copy(), f.rotation[:, 2].copy()),
        )
        del self.recent[self.size - 1 :]
        return dst, views

    def required(self, f, views):
        # Sparse raw depth may never overlap on a particular pixel. On slow
        # connections, reduce the requirement to the available recent views.
        return 0 if f.mode == "raw" else min(len(views), (self.size - 1) // 2)

    def compute(self, shader, ctx, f, matrix, raw):
        dst, views = self.select(f, matrix)
        transforms = np.zeros((8, 4, 4), "f")
        slots = np.zeros(8, np.int32)
        for i, (slot, transform) in enumerate(views):
            slots[i], transforms[i] = slot, transform
        shader["dims"].value = f.depth.shape[::-1]
        shader["dst"].value = dst
        shader["required"].value = self.required(f, views)
        shader["count"].value = len(views)
        shader["prior"].write(transforms)
        shader["slots"].write(slots)
        # Borrow binding 0 only between spatial filtering and association.
        self.buffer.bind_to_storage_buffer(0)
        shader.run((f.depth.size + 255) // 256)
        ctx.memory_barrier()
        raw.bind_to_storage_buffer(0)

    def numpy(self, f, matrix):
        dst, views = self.select(f, matrix)
        d = np.where(f.confidence > 96, f.depth, 0)
        self.saved[dst] = d
        if not views:
            return f
        h, w = d.shape
        v, u = np.nonzero(d)
        z = d[v, u].astype("f") * np.float32(0.001)
        gate = np.minimum(0.045, 0.012 + 0.014 * z)
        ray = np.column_stack((u, v, np.ones_like(u))).astype("f")
        sums = np.zeros_like(z)
        total = np.ones_like(z)
        behind = np.zeros(len(z), np.uint8)
        for slot, transform in views:
            r = ray @ transform[:3, :3]
            q = r * z[:, None] + transform[3, :3]
            x, y = np.rint(q[:, :2] / np.maximum(0.2, q[:, 2:])).astype(np.int32).T
            inside = (
                (q[:, 2] >= 0.2)
                & (r[:, 2] >= 0.65)
                & (x >= 0)
                & (x < w)
                & (y >= 0)
                & (y < h)
            )
            prev = self.saved[slot][y.clip(0, h - 1), x.clip(0, w - 1)]
            delta = (prev.astype("f") * np.float32(0.001) - q[:, 2]) / np.maximum(
                0.65, r[:, 2]
            )
            # A reliably measured background behind this candidate is
            # evidence of a transient foreground. Wait for it to settle.
            behind += inside & (delta > 0.09)
            keep = inside & (prev != 0) & (np.abs(delta) <= gate)
            sums += np.where(keep, delta, 0)
            total += keep
        out = f.depth.copy()
        required = self.required(f, views)
        # Require more repeats for smooth depth than for reliable Raw samples.
        keep = total > np.where(f.confidence[v, u] >= 160, required // 2, required)
        keep &= behind < 2
        out[v, u] = np.where(keep, np.rint(1000 * (z + sums / total)), 0).astype("<u2")
        return replace(f, depth=out)
