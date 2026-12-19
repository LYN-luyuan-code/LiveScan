"""Independent orbit camera geometry, in metres and normalized JPEG coordinates."""

import numpy as np

from .overlay import unit_basis
from .visibility import facing

SIZE = np.array([960.0, 640.0])
FOCAL = SIZE[1] * 1.05
NEAR = 0.045


def fit(data):
    """Frame the front view once. Subsequent map growth does not change this pivot."""
    if not len(data):
        return None
    xyz = data[:, :3]
    # Reduce each strided column independently instead of making two passes
    # through a 400k x 3 unaligned reduction on the event loop.
    lo = np.array([c.min() for c in xyz.T])
    hi = np.array([c.max() for c in xyz.T])
    sample = (
        data
        if len(data) <= 12000
        else data[np.linspace(0, len(data) - 1, 12000, dtype=np.intp)]
    )
    if len(data) >= 64:
        # Keep real extrema near the central 99% box, exclude isolated flying pixels.
        trim = max(1, len(sample) // 200)
        left, right = np.partition(
            sample[:, :3], [trim, len(sample) - trim - 1], axis=0
        )[[trim, -trim - 1]]
        pad = max(0.03, 0.12 * np.linalg.norm(right - left))
        lo, hi = np.maximum(lo, left - pad), np.minimum(hi, right + pad)
    center = (lo + hi) * 0.5
    half = (hi - lo) * 0.5
    # Include the front edge of the box, image padding and Gaussian footprints.
    sigma = np.percentile(sample[:, 6], 95)
    distance = half[2] + max(
        0.25, np.max((half[:2] + 2.7 * sigma) * FOCAL / (0.45 * SIZE))
    )
    return (*map(float, center), float(1.4 * distance))


def _axes(pose):
    return unit_basis(*np.radians(pose[:2]))


def _pick(data, center, base, pose, focus):
    """Intersect the clicked pixel with projected ellipses, keeping the front layer."""
    if not len(data):
        return center
    right, up, back = _axes(pose)
    distance = base / pose[2]
    pixel = (np.asarray(focus) - 0.5) * SIZE
    mesh = getattr(data, "mesh", None)
    if mesh is not None:
        from .mesh_view import pick

        ray = -back + (right * pixel[0] - up * pixel[1]) / FOCAL
        hit = pick(mesh, center + back * distance, ray, NEAR)
        return center if hit is None else hit
    # Broad phase uses the shader's maximum sprite half width of 48 pixels.
    xyz = data[:, :3]
    z = float(distance + center @ back) - np.einsum("ij,j->i", xyz, back)
    hit = z > NEAR
    for axis, offset in ((right, pixel[0]), (up, -pixel[1])):
        projected = np.einsum("ij,j->i", xyz, axis) - float(center @ axis)
        hit &= np.abs(projected - z * float(offset / FOCAL)) <= float(48 / FOCAL) * z
    if not hit.any():
        return center
    observed = getattr(data, "observed", None)
    pts = np.asarray(data)[hit]
    z = z[hit]
    to_eye = distance * back - (pts[:, :3] - center)
    coverage = facing(pts[:, 8:11], to_eye, None if observed is None else observed[hit])
    visible = coverage > 0
    if not visible.any():
        return center
    pts, z, coverage = pts[visible], z[visible], coverage[visible]
    # Match render.py's perspective Jacobian, surfel normal, low-pass term and
    # point-size clamp. Distances below are in the camera's +Y-up pixel plane.
    axes = np.stack([right, up], axis=1)
    projected = (pts[:, :3] - center) @ axes
    slope = projected / np.maximum(z[:, None], 0.05)
    offset = projected / z[:, None] * FOCAL - pixel * [1.0, -1.0]
    normal = pts[:, 8:11]
    n = normal @ axes + slope * (normal @ back)[:, None]
    scale = (pts[:, 6] * FOCAL / np.maximum(z, 0.05)) ** 2
    diagonal = (1 + slope * slope - 0.91 * n * n) * scale[:, None] + 0.28
    xx, yy = diagonal.T
    xy = (slope[:, 0] * slope[:, 1] - 0.91 * n[:, 0] * n[:, 1]) * scale
    extent = np.clip(2.7 * np.sqrt(np.maximum(xx, yy)), 1.25, 48.0)
    dx, dy = offset.T
    radius2 = (yy * dx * dx - 2 * xy * dx * dy + xx * dy * dy) / np.maximum(
        xx * yy - xy * xy, 1e-8
    )
    fade = np.clip((z - NEAR) / (0.35 * NEAR), 0, 1)
    alpha = (
        np.minimum(0.96, 0.82 + 0.07 * pts[:, 7])
        * np.exp(-0.5 * radius2)
        * fade**2
        * (3 - 2 * fade)
        * coverage
    )
    covered = (np.abs(offset) <= extent[:, None]).all(axis=1) & (radius2 <= 7.29)
    idx = np.flatnonzero(covered)
    if not len(idx):
        return center
    order = idx[np.argsort(z[idx])]
    # Ignore nearly transparent grazing hits. Stop at the first visible surface,
    # then prefer a point close to the optical ray within that surface only.
    opacity = 1 - np.cumprod(1 - alpha[order])
    layer = np.searchsorted(opacity, 0.22)
    if layer >= len(order):
        return center
    front = order[layer]
    same = np.abs(z[order] - z[front]) <= max(0.002, min(0.02, float(pts[front, 6])))
    local = order[same]
    best = local[np.argmax(alpha[local])]
    selected = pts[best, :3]
    # A single outlier can project to the exact pixel from arbitrarily far away.
    if np.linalg.norm(selected - center) > 2 * base and len(local) < 3:
        return center
    return selected.astype(float)


def adjust(data, pivot, old_pose, pose, pan=None, cursor=None, focus=None):
    """Apply a one-shot hit or a cursor-relative zoom followed by a drag."""
    if pivot is None:
        pivot = fit(data)
        if pivot is None:
            return None
    center = np.array(pivot[:3], float)
    base = pivot[3]
    if focus is not None:
        center = _pick(data, center, base, old_pose, focus)
    distance = base / pose[2]
    right, up, _ = _axes(pose)
    if cursor is not None and old_pose[2] != pose[2]:
        x, y = (np.asarray(cursor) - 0.5) * SIZE / FOCAL
        r, u, _ = _axes(old_pose)
        center += (r * x - u * y) * (base / old_pose[2]) - (
            right * x - up * y
        ) * distance
    if pan is not None:
        x, y = np.asarray(pan) * SIZE / FOCAL
        center -= (right * x - up * y) * distance
    return (*map(float, center), float(base))
