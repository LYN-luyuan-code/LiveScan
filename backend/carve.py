"""Persistent GL mirror for full-map free-space checks on the depth worker."""

from pathlib import Path

import numpy as np

from . import native

_patch = native._kernel(
    "rg_voxel_patch", [native.ptr, native.ptr, native.integer, native.ptr]
)


class Carver:
    def __init__(self, ctx, capacity):
        self.shared = ctx is not True
        self.ctx = ctx if self.shared else None
        self.capacity = capacity
        self.shader = None
        self.buffers = []
        self.staging = None
        self.reset()

    def reset(self):
        self.full = True
        self.changes = []
        self.restart = False

    def close(self):
        for b in self.buffers:
            b.release()
        self.buffers = []
        if self.staging is not None:
            self.staging.release()
            self.staging = None
        if self.shader is not None:
            self.shader.release()
            self.shader = None
        if self.ctx and not self.shared:
            self.ctx.release()
        self.ctx = None
        self.reset()

    def _init(self):
        if self.ctx is None:
            import moderngl as gl

            self.ctx = gl.create_standalone_context(require=430)
        self.shader = self.ctx.compute_shader(
            Path(__file__).with_name("carve.glsl").read_text()
        )
        max_mask = ((self.capacity + 255) // 256) * 32
        for i, size in enumerate(
            (self.capacity * 16, self.capacity * 4, 8 * 1048576 + 2 * max_mask)
        ):
            b = self.ctx.buffer(reserve=size)
            self.buffers.append(b)
            b.bind_to_storage_buffer(i + 5)
        self.staging = self.ctx.buffer(reserve=2 * max_mask)
        self.patch = np.empty((min(131072, self.capacity), 5), "f")

    def prepare(self):
        if self.buffers:
            return
        self._init()
        # Compile and execute the shader branches before accepting a scan.
        self.shader["count"].value = 0
        self.shader["dims"].value = (1, 1)
        for patching, classify in ((True, False), (False, True), (False, False)):
            self.shader["patching"].value = patching
            self.shader["classify"].value = classify
            self.shader.run(1)
            self.ctx.memory_barrier()
        self.ctx.finish()

    def touch(self, added_start, added_end, changed):
        # integrate() reuses its index scratch space immediately after returning.
        if self.full:
            return
        if len(changed):
            self.changes.append(changed.copy())
        if added_end > added_start:
            self.changes.append(np.arange(added_start, added_end, dtype=np.int32))
        if len(self.changes) > 64:
            self.reset()

    def _flush(self, rows):
        positions, votes, work = self.buffers
        if self.full:
            # Initial upload or a change to the voxel scale. All row IDs are new.
            for start in range(0, len(rows), 131072):
                block = rows[start : start + 131072]
                vec = block[:, :4].copy()
                vec[:, 3] = block[:, 7]
                positions.write(vec, offset=start * 16)
            self.full = False
            self.restart = True
        else:
            self.shader["patching"].value = True
            for ids in self.changes:
                # Row moves and later integration can touch the same ID. Submit
                # sequentially so no two shader invocations race on a row.
                if len(ids) and ids.max() >= len(rows):
                    ids = ids[ids < len(rows)]
                for start in range(0, len(ids), 131072):
                    part = ids[start : start + 131072]
                    update = self.patch[: len(part)]
                    if (
                        _patch is not None
                        and part.dtype == np.int32
                        and part.flags.c_contiguous
                    ):
                        _patch(
                            rows.ctypes.data,
                            part.ctypes.data,
                            len(part),
                            update.ctypes.data,
                        )
                    else:
                        update.view("u4")[:, 0] = part
                        subset = rows[part]
                        update[:, 1:4] = subset[:, :3]
                        update[:, 4] = subset[:, 7]
                    work.write(update)
                    self.shader["count"].value = len(part)
                    self.shader.run((len(part) + 255) // 256)
                    self.ctx.memory_barrier()
        self.changes.clear()
        if self.restart:
            votes.clear()
            self.restart = False

    def submit(self, rows, frame, region, far, radius):
        """Queue free-space, radius and occlusion checks without waiting for GL."""
        if not self.buffers:
            self._init()
        self._flush(rows)
        if frame.depth.size > 1048576:
            raise ValueError("depth image exceeds RGS limit")
        h, w = frame.depth.shape
        shader = self.shader
        shader["patching"].value = False
        shader["dims"].value = (w, h)
        shader["lens"].value = tuple(frame.kd)
        shader["eye"].value = tuple(frame.translation)
        # Row-major camera-to-world bytes are column-major world-to-camera.
        shader["worldToCamera"].write(np.ascontiguousarray(frame.rotation, dtype="f"))
        shader["sphere"].value = (
            tuple(region) if region is not None else (0.0, 0.0, 0.0, 0.0)
        )
        shader["farLimit"].value = far
        shader["liveRadius"].value = radius
        shader["count"].value = len(rows)
        work = self.buffers[2]
        packed = frame.depth.astype("u4", order="C")
        packed |= (
            np.uint32(255 << 16)
            if frame.confidence is None
            else frame.confidence.astype("u4") << 16
        )
        work.write(packed)
        shader["classify"].value = True
        shader.run((packed.size + 255) // 256)
        self.ctx.memory_barrier()
        shader["classify"].value = False
        groups = (len(rows) + 255) // 256
        shader.run(groups)
        self.ctx.memory_barrier()
        length = groups * (64 if radius else 32)
        self.ctx.copy_buffer(
            self.staging, work, size=length, read_offset=2 * packed.nbytes
        )
        return groups, length

    def collect(self, ticket, limit):
        groups, length = ticket
        masks = np.frombuffer(self.staging.read(length), "<u4")
        return self._indices(masks[: groups * 8], limit), self._indices(
            masks[groups * 8 :], self.capacity
        )

    @staticmethod
    def _indices(masks, limit):
        nonzero = np.flatnonzero(masks)
        if not len(nonzero):
            return np.empty(0, np.int32)
        # Each selected word has >=1 candidate, so reading more cannot affect
        # the first limit rows. Work is bounded even after a large occlusion.
        nonzero = nonzero[:limit]
        bits = np.unpackbits(masks[nonzero].view("u1"), bitorder="little")
        indices = np.flatnonzero(bits)[:limit]
        return (nonzero[indices // 32] * 32 + (indices % 32)).astype(np.int32)
