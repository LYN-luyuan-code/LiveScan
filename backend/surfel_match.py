"""Conservative map-space association for estimates, with a NumPy reference."""

import logging
from pathlib import Path

import numpy as np

NONE = np.uint32(0xFFFFFFFF)
ROW_MASK = np.uint32(0x3FFFFF)


def project(points, frame):
    local = (points - frame.translation) @ frame.rotation
    z = -local[:, 2]
    uv = np.rint(
        local[:, :2] * [1, -1] / np.maximum(z[:, None], 0.01) * frame.kd[:2]
        + frame.kd[2:]
    ).astype(np.int32)
    h, w = frame.depth.shape
    valid = (
        (z >= 0.2)
        & (z <= 8)
        & (uv[:, 0] >= 0)
        & (uv[:, 0] < w)
        & (uv[:, 1] >= 0)
        & (uv[:, 1] < h)
    )
    return uv, z, valid


def numpy_match(rows, samples, frame, voxel, region, live_radius, guard=False):
    h, w = frame.depth.shape
    raster = np.full(h * w, NONE, "u4")
    for start in range(0, len(rows), 131072):
        block = rows[start : start + 131072]
        uv, z, valid = project(block[:, :3], frame)
        normals = block[:, 8:11]
        toward = frame.translation - block[:, :3]
        valid &= (
            (block[:, 7] >= 1.5)
            & (np.linalg.norm(normals, axis=1) >= 0.7)
            & (
                np.einsum("ij,ij->i", normals, toward)
                >= 0.2 * np.linalg.norm(toward, axis=1)
            )
        )
        indices = np.flatnonzero(valid).astype("u4")
        coords = uv[indices]
        codes = ((z[indices] * 125).astype("u4") << 22) | (indices + np.uint32(start))
        np.minimum.at(raster, coords[:, 0] + coords[:, 1] * w, codes)
    uv, z, valid = project(samples[:, :3], frame)
    valid &= np.linalg.norm(samples[:, 8:11], axis=1) >= 0.7
    tangent_limit = np.minimum(0.035, np.maximum(1.25 * voxel, z / min(frame.kd[:2])))
    depth_limit = np.minimum(0.055, 0.012 + 0.014 * z)
    votes = np.zeros(len(samples), "u1")
    overlap = np.zeros(len(samples), "u1")
    best = np.full(len(samples), 100, "f")
    nearest = best.copy()
    target = samples[:, :3].copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            xy = uv + [dx, dy]
            keep = (
                valid
                & (xy[:, 0] >= 0)
                & (xy[:, 0] < w)
                & (xy[:, 1] >= 0)
                & (xy[:, 1] < h)
            )
            ids = np.flatnonzero(keep)
            codes = raster[xy[ids, 0] + xy[ids, 1] * w]
            ids, codes = ids[codes != NONE], codes[codes != NONE]
            old = rows[codes & ROW_MASK]
            diff = samples[ids, :3] - old[:, :3]
            n = old[:, 8:11]
            plane = np.einsum("ij,ij->i", diff, n)
            lateral = np.linalg.norm(diff - n * plane[:, None], axis=1)
            distance = np.linalg.norm(diff, axis=1)
            appearance = np.linalg.norm(samples[ids, 3:6] - old[:, 3:6], axis=1)
            parallel = np.einsum("ij,ij->i", samples[ids, 8:11], n) >= 0.90
            allowed = np.ones(len(ids), bool)
            if region:
                allowed &= np.linalg.norm(old[:, :3] - region[:3], axis=1) <= region[3]
            if live_radius:
                allowed &= (
                    np.linalg.norm(old[:, :3] - frame.translation, axis=1)
                    <= live_radius
                )
            if guard:
                # A similar plane already occupies this footprint. Keep a distinct
                # nearer foreground, but never add a second skin behind the old one.
                same = allowed & parallel & (plane < 0.18)
                overlap[ids[same]] += 2 if dx == dy == 0 else 1
            consistent = (
                (np.abs(plane) <= depth_limit[ids])
                & (lateral <= tangent_limit[ids])
                & (distance <= depth_limit[ids])
                & (appearance <= 0.20)
                & parallel
                & allowed
            )
            votes[ids[consistent]] += 1
            score = lateral + 0.55 * np.abs(plane) + appearance * 0.016
            take = consistent & (score < best[ids])
            select = ids[take]
            best[select], nearest[select], target[select] = (
                score[take],
                distance[take],
                old[take, :3],
            )
    matched = (votes >= 2) | ((votes == 1) & (nearest <= 0.65 * voxel))
    samples = samples.copy()
    samples[matched, :3] = target[matched]
    return samples[matched | (overlap < 2)] if guard else samples, int(matched.sum())


class SurfelMatcher:
    def __init__(self, ctx):
        self.ctx = ctx
        self.buffers = {}
        self.shader = None
        self.source = None
        self.uploaded_rows = 0
        if ctx:
            try:
                self.shader = ctx.compute_shader(
                    Path(__file__).with_name("surfel_match.glsl").read_text()
                )
            except Exception:
                logging.getLogger(__name__).exception(
                    "Map association GPU shader unavailable"
                )

    def reset(self):
        for buffer in self.buffers.values():
            buffer.release()
        self.buffers.clear()
        self.source = None
        self.uploaded_rows = 0

    def close(self):
        self.reset()
        if self.shader:
            self.shader.release()
            self.shader = None

    def buffer(self, binding, size):
        buffer = self.buffers.get(binding)
        if buffer is None or buffer.size < size:
            if buffer is not None:
                buffer.release()
            buffer = self.ctx.buffer(reserve=max(4, size), dynamic=True)
            self.buffers[binding] = buffer
        buffer.bind_to_storage_buffer(binding)
        return buffer

    def apply(
        self,
        rows,
        samples,
        frame,
        voxel,
        region=None,
        live_radius=0.0,
        *,
        cloud=None,
        guard=False,
    ):
        if not len(rows) or not len(samples) or len(rows) > int(ROW_MASK) + 1:
            return samples, 0
        if self.shader:
            try:
                return self.compute(
                    rows, samples, frame, voxel, region, live_radius, cloud, guard
                )
            except Exception:
                logging.getLogger(__name__).exception(
                    "Map association failed on GL; using NumPy"
                )
                self.close()
        return numpy_match(rows, samples, frame, voxel, region, live_radius, guard)

    def sync_map(self, rows, cloud):
        existing = self.buffers.get(9)
        data = self.buffer(9, (len(rows) + 65535) // 65536 * 65536 * 44)
        dirty = cloud.take_mirror_updates() if cloud is not None else None
        if (
            dirty is None
            or self.source is not cloud
            or existing is not data
            or sum(map(len, dirty)) >= 0.35 * len(rows)
        ):
            data.write(np.ascontiguousarray(rows, "f"))
            self.uploaded_rows = len(rows)
        elif dirty:
            ids = np.unique(np.concatenate(dirty))
            ids = ids[ids < len(rows)]
            self.uploaded_rows = len(ids)
            if len(ids):
                patch = np.empty((len(ids), 12), "u4")
                patch[:, 0] = ids
                patch[:, 1:] = rows[ids].view("u4")
                self.buffer(13, (len(ids) + 4095) // 4096 * 4096 * 48).write(patch)
                self.shader["updateCount"].value = len(ids)
                self.shader["passKind"].value = 2
                self.shader.run((len(ids) + 255) // 256)
                self.ctx.memory_barrier()
        else:
            self.uploaded_rows = 0
        self.source = cloud

    def compute(self, rows, samples, frame, voxel, region, live_radius, cloud, guard):
        h, w = frame.depth.shape
        p = self.shader
        self.buffer(13, 4)
        self.sync_map(rows, cloud)
        incoming = self.buffer(10, (len(samples) + 4095) // 4096 * 4096 * 44)
        raster = self.buffer(11, h * w * 4)
        counter = self.buffer(12, 8)
        incoming.write(np.ascontiguousarray(samples, "f"))
        raster.clear(chunk=b"\xff" * 4)
        counter.clear()
        for name, value in {
            "dims": (w, h),
            "kd": tuple(frame.kd),
            "eye": tuple(frame.translation),
            "region": region or (0.0, 0.0, 0.0, 0.0),
            "liveRadius": live_radius,
            "voxel": voxel,
            "guardOverlap": int(guard),
            "mapCount": len(rows),
            "sampleCount": len(samples),
        }.items():
            p[name].value = value
        p["rotation"].write(np.ascontiguousarray(frame.rotation.T, "f"))
        p["passKind"].value = 0
        p.run((len(rows) + 255) // 256)
        self.ctx.memory_barrier()
        p["passKind"].value = 1
        p.run((len(samples) + 255) // 256)
        self.ctx.memory_barrier()
        matched, rejected = map(int, np.frombuffer(counter.read(8), "u4"))
        if not matched and not rejected:
            return samples, 0
        result = np.frombuffer(incoming.read(len(samples) * 44), "f").reshape(-1, 11)
        return result[result[:, 7] > 0] if rejected else result.copy(), matched
