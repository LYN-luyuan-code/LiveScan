"""Build a separate textured surface from verified RGB views, never carving the map."""

from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import moderngl as gl
import numpy as np

from .pose_graph import adjust
from .vision import AXES, lens, unproject


@dataclass
class Mesh:
    vertices: np.ndarray
    faces: np.ndarray
    atlas: np.ndarray
    spacing: float
    views: int
    loops: int = 0


def matrix(v):
    h, w = v.gray.shape
    projection = lens(v.k)
    projection[:2, 2] += 0.5
    projection[:2] /= np.array([[w], [h]])
    m = np.eye(4, dtype="f")
    m[:3, :3] = projection @ AXES @ v.rotation.T
    m[:3, 3] = -m[:3, :3] @ v.translation
    return m


def limit_depth(v, region):
    """Mask capture and export regions separately from pose estimation."""
    if v.mask is None and region is None:
        return v.depth
    valid = v.mask.copy() if v.mask is not None else np.ones(v.depth.shape, bool)
    if region is not None:
        center = (np.asarray(region[:3], "f") - v.translation) @ v.rotation @ AXES
        y, x = np.ogrid[: v.depth.shape[0], : v.depth.shape[1]]
        depth = v.depth
        dist = ((x.astype("f") - v.k[2]) / v.k[0] * depth - center[0]) ** 2
        dist += ((y.astype("f") - v.k[3]) / v.k[1] * depth - center[1]) ** 2
        dist += (depth - center[2]) ** 2
        valid &= dist <= region[3] ** 2
    return np.where(valid, v.depth, 0)


def volume_bounds(views, quality):
    samples = []
    for v in views:
        z = v.depth[::8, ::8]
        y, x = np.nonzero((z > 0.2) & (z <= v.far))
        if len(x):
            q = unproject(np.stack((x, y), 1) * 8, z[y, x], v.k)
            samples.append(q @ (v.rotation @ AXES).T + v.translation)
    if not samples:
        raise ValueError("No surface")
    points = np.concatenate(samples)
    lo, hi = np.percentile(points, [0.15, 99.85], axis=0)
    extent = hi - lo
    length, limit = {
        "balanced": (0.008, 11000000),
        "high": (0.005, 17000000),
        "ultra": (0.003, 24000000),
    }[quality]
    # Bound both VRAM and host RAM. Long, thin scenes also have a per-axis cap.
    step = max(length, float(extent.max() / 500))
    while True:
        size = np.ceil(extent / step).astype(int) + 8
        if np.prod(size) <= limit:
            return (lo - 3 * step).astype("f"), tuple(map(int, size)), step
        step *= 1.07


class TooDense(ValueError):
    """Retry this snapshot with fewer cells, without changing the original map."""


def extract(field, origin, step):
    """Surface nets. An observed sign-changing edge connects its four cells."""
    z, y, x = field.shape
    strides = (1, x, x * y)
    flat = field.ravel()
    ids = []
    points = []
    for axis, stride in enumerate(strides):
        a = field.swapaxes(2, 2 - axis)
        left, right = a[:, :, :-1], a[:, :, 1:]
        hit = ((left < 0) != (right < 0)) & (left < 99) & (right < 99)
        if np.count_nonzero(hit) + sum(map(len, ids)) > 850000:
            raise TooDense
        iz, iy, ix = np.nonzero(hit.swapaxes(2, 2 - axis))
        ok = (ix > 0) & (iy > 0) & (iz > 0) & (ix < x - 1) & (iy < y - 1) & (iz < z - 1)
        xyz = np.stack((ix[ok], iy[ok], iz[ok]), 1).astype("i4")
        base = xyz @ np.asarray(strides, "i4")
        u, v = strides[(axis + 1) % 3], strides[(axis + 2) % 3]
        quad = base[:, None] + np.asarray([-u - v, -v, 0, -u], "i4")
        negative = flat[base] > 0
        quad[negative] = quad[negative, ::-1]
        p = xyz.astype("f")
        p[:, axis] += flat[base] / (flat[base] - flat[base + stride])
        ids.append(quad)
        points.append(p)
    quads = np.concatenate(ids)
    if len(quads) < 20:
        raise ValueError("Insufficient support")
    _cells, inverse = np.unique(quads.ravel(), return_inverse=True)
    counts = np.bincount(inverse)
    # Average actual edge intersections, keeping each vertex inside its cell.
    vertices = np.array(
        [
            np.bincount(inverse, weights=np.repeat(c, 4)) / counts
            for c in np.concatenate(points).T
        ],
        "f",
    ).T
    quads = inverse.reshape(-1, 4)
    quads = quads[(counts[quads] >= 2).all(1)]
    faces = quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3).astype("u4")
    return np.ascontiguousarray(vertices * step + origin, "f"), faces


def smooth(vertices, faces):
    """Remove detached specks, then relax local ripples without filling holes."""
    root = np.arange(len(vertices), dtype="i4")
    for _ in range(24):
        groups = root[faces]
        low = groups.min(1)
        high = groups.max(1)
        active = low != high
        if not active.any():
            break
        np.minimum.at(root, high[active], low[active])
        root = root[root[root]]
    faces = faces[np.bincount(root)[root[faces[:, 0]]] >= 32]
    ids = faces.ravel()
    degree = np.bincount(ids, minlength=len(root))
    for strength in (0.55, -0.38, 0.5):
        centers = vertices[faces].mean(1)
        for column in range(3):
            total = np.bincount(
                ids, weights=np.repeat(centers[:, column], 3), minlength=len(root)
            )
            vertices[:, column] += (
                strength
                * (total / np.maximum(degree, 1) - vertices[:, column])
                * (degree > 2)
            )
    return vertices, faces


def depth_layer(view, edge):
    z = cv2.resize(view.depth, (edge, edge), interpolation=cv2.INTER_NEAREST_EXACT)
    z = cv2.bilateralFilter(z, 5, 0.03, 2)
    valid = (z > 0.2) & (z <= view.far)
    # Exclude silhouette transitions to prevent bridging separate objects.
    kernel = np.ones((3, 3), "u1")
    valid &= cv2.dilate(z, kernel) - cv2.erode(z, kernel) < 0.06 + 0.09 * z
    return np.where(valid, z, 0).astype("f")


def refine_depth(ctx, views, matrices, texture, edge, quality):
    # Pick baselines with parallax. Pure rotation gives no depth evidence.
    neighbors = np.full((len(views), 4), -1, "i4")
    positions = np.stack([v.translation for v in views])
    forward = np.stack([v.rotation[:, 2] for v in views])
    for i, v in enumerate(views):
        d = positions - positions[i]
        baseline = np.linalg.norm(np.cross(d, forward[i]), axis=1)
        axis = forward @ forward[i]
        valid = (axis > 0.84) & (baseline > 0.03) & (np.linalg.norm(d, axis=1) < 0.45)
        order = np.argsort(
            np.abs(baseline - 0.14) + 0.5 * (1 - axis) + np.abs(d @ forward[i])
        )
        ids = order[valid[order]][:4]
        neighbors[i, : len(ids)] = ids
    if not np.any(neighbors[:, 1] >= 0):
        return texture
    prog = ctx.compute_shader(Path(__file__).with_name("photometric.glsl").read_text())
    near = ctx.buffer(neighbors)
    near.bind_to_storage_buffer(2)
    rays = ctx.buffer(np.ascontiguousarray(np.linalg.inv(matrices).transpose(0, 2, 1)))
    rays.bind_to_storage_buffer(3)
    size = (edge, edge, len(views))
    rgb = ctx.texture_array(
        size,
        3,
        np.stack(
            [
                cv2.resize(v.rgb, (edge, edge), interpolation=cv2.INTER_AREA)
                for v in views
            ]
        ),
        alignment=1,
    )
    rgb.use(1)
    output = ctx.texture_array(size, 1, dtype="f4")
    output.filter = (gl.NEAREST, gl.NEAREST)
    output.bind_to_image(0, read=False, write=True)
    prog["measurements"].value = 0
    prog["rgb"].value = 1
    prog["steps"].value = 6 if quality == "high" else 10
    for i in range(len(views)):
        prog["layer"].value = i
        prog.run(edge // 8, edge // 8)
    ctx.memory_barrier()
    rgb.release()
    near.release()
    rays.release()
    texture.release()
    output.use(0)
    return output


def build_gpu(ctx, views, quality, region=None):
    origin, size, step = volume_bounds(views, quality)
    shader = ctx.compute_shader(Path(__file__).with_name("surface.glsl").read_text())
    assign = ctx.compute_shader(Path(__file__).with_name("texture.glsl").read_text())
    matrices = np.stack([matrix(v) for v in views])
    transform = ctx.buffer(np.ascontiguousarray(matrices.transpose(0, 2, 1)))
    transform.bind_to_storage_buffer(1)
    edge = {"balanced": 320, "high": 384, "ultra": 448}[quality]
    texture = ctx.texture_array(
        (edge, edge, len(views)),
        1,
        np.stack([depth_layer(v, edge) for v in views]),
        dtype="f4",
    )
    texture.filter = (gl.NEAREST, gl.NEAREST)
    texture.use(0)
    if quality in ("high", "ultra"):
        texture = refine_depth(ctx, views, matrices, texture, edge, quality)
    for prog in (shader, assign):
        prog["measurements"].value = 0
        prog["spacing"].value = step
        prog["views"].value = len(views)
    shader["origin"].value = tuple(origin)
    for attempt in range(4):
        grid = ctx.buffer(reserve=4 * int(np.prod(size)))
        grid.bind_to_storage_buffer(0)
        shader["extent"].value = size
        shader["spacing"].value = step
        for z in range(0, size[2], 16):
            shader["base"].value = z
            shader.run((size[0] + 7) // 8, (size[1] + 7) // 8, 8)
        ctx.memory_barrier()
        field = np.frombuffer(grid.read(), "f").reshape(size[::-1])
        grid.release()
        try:
            vertices, faces = extract(field, origin, step)
            break
        except TooDense:
            if attempt == 3:
                raise
            step *= 1.32
            size = tuple(int(np.ceil(a / 1.32)) + 1 for a in size)
        finally:
            del field
    assign["spacing"].value = step
    vertices, faces = smooth(vertices, faces)
    if region:
        inside = np.sum((vertices - region[:3]) ** 2, axis=1) <= region[3] ** 2
        faces = faces[inside[faces].all(axis=1)]
    if not len(faces):
        raise ValueError("No triangles")
    quality_score = [
        np.clip(np.sqrt(cv2.Laplacian(v.gray, cv2.CV_32F).var() / 130), 0.55, 1.15)
        for v in views
    ]
    eyes = ctx.buffer(
        np.column_stack(([v.translation for v in views], quality_score)).astype("f")
    )
    eyes.bind_to_storage_buffer(2)
    pos = ctx.buffer(np.column_stack((vertices, np.ones(len(vertices), "f"))))
    pos.bind_to_storage_buffer(3)
    index = ctx.buffer(np.ascontiguousarray(faces))
    index.bind_to_storage_buffer(4)
    labels = ctx.buffer(reserve=4 * len(faces))
    labels.bind_to_storage_buffer(0)
    assign["total"].value = len(faces)
    assign.run((len(faces) + 127) // 128)
    ctx.memory_barrier()
    owners = np.frombuffer(labels.read(), "i4")
    return atlas(views, matrices, vertices, faces, owners, step)


def atlas(views, matrices, vertices, faces, owners, step):
    used = np.flatnonzero(owners >= 0)
    if len(used) < 30:
        raise ValueError("No supported texture")
    used = used[np.argsort(owners[used], kind="stable")]
    labels, starts = np.unique(owners[used], return_index=True)
    columns = int(np.ceil(np.sqrt(len(labels))))
    rows = (len(labels) + columns - 1) // columns
    edge = min(640, 4096 // columns)
    image = np.zeros((rows * edge, columns * edge, 3), "u1")
    output = []
    triangles = []
    offset = 0
    for slot, (label, indices) in enumerate(zip(labels, np.split(used, starts[1:]))):
        i, j = divmod(slot, columns)
        v = views[label]
        ids, remap = np.unique(faces[indices].ravel(), return_inverse=True)
        p = vertices[ids]
        m = matrices[label]
        q = p @ m[:3, :3].T + m[:3, 3]
        uv = q[:, :2] / np.maximum(q[:, 2:], 0.01)
        tri = remap.reshape(-1, 3)
        valid = ((uv >= 0) & (uv <= 1)).all(1) & (q[:, 2] > 0.18)
        tri = tri[valid[tri].all(1)]
        if not len(tri):
            continue
        # Mask unused areas instead of embedding complete camera images in GLB.
        pixels = np.rint(uv * (edge - 5) + 2).astype("i4")
        mask = np.zeros((edge, edge), "u1")
        cv2.fillPoly(mask, list(pixels[tri]), 255)
        mask = cv2.dilate(mask, np.ones((5, 5), "u1"))
        patch = cv2.resize(v.rgb, (edge - 4, edge - 4), interpolation=cv2.INTER_LINEAR)
        tile = image[i * edge : (i + 1) * edge, j * edge : (j + 1) * edge]
        tile[2:-2, 2:-2] = patch
        tile[mask == 0] = 0
        tex = ((np.clip(uv, 0, 1) * (edge - 4) + 2) / edge + [j, i]) / [columns, rows]
        output.append(np.column_stack((p, tex)).astype("f"))
        triangles.append((tri + offset).astype("u4"))
        offset += len(p)
    if not triangles:
        raise ValueError("No projected surface")
    return Mesh(
        np.concatenate(output), np.concatenate(triangles), image, step, len(views)
    )


def reconstruct(views, quality, region=None):
    corrected, edges = adjust(views)
    limit = {"balanced": 64, "high": 81, "ultra": 100}[quality]
    selected = [
        corrected[i]
        for i in np.linspace(0, len(views) - 1, min(limit, len(views)), dtype=int)
    ]
    ctx = gl.create_standalone_context(require=430)
    try:
        masked = [replace(v, depth=limit_depth(v, region)) for v in selected]
        mesh = build_gpu(ctx, masked, quality, region)
    finally:
        ctx.release()
    mesh.loops = sum(e.loop for e in edges)
    return mesh, corrected
