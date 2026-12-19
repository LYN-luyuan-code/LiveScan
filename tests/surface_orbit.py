"""Isolated synthetic 360-degree object orbit with injected pose drift and known depth."""

import time

import cv2
import numpy as np

from backend.pose_graph import View
from backend.surface import reconstruct
from backend.tracking import rotation_angle
from backend.vision import AXES


def orbit():
    # Intersect camera rays with a 56 x 50 x 42 cm box. Different random
    # patterns on each face prevent an accidental symmetric match.
    rng = np.random.default_rng(817)
    texture = cv2.GaussianBlur(rng.integers(0, 256, (6 * 256, 256, 3), "u1"), (5, 5), 1)
    h, w = 240, 320
    k = np.array([300, 300, 159.5, 119.5], "f")
    yy, xx = np.indices((h, w), dtype="f")
    ray = np.stack(((xx - k[2]) / k[0], (yy - k[3]) / k[1], np.ones_like(xx)), 2)
    bounds = np.array([0.28, 0.25, 0.21], "f")
    for index, a in enumerate(np.linspace(0, 2 * np.pi, 49)):
        rotation = cv2.Rodrigues(np.array([0, a, 0], "f"))[0]
        center = rotation[:, 2] * 1.08
        d = ray @ (rotation @ AXES).T
        inv = np.where(abs(d) > 1e-7, d, 1e-7)
        left, right = (-bounds - center) / inv, (bounds - center) / inv
        enter = np.minimum(left, right)
        depth = enter.max(2)
        valid = (depth > 0) & (depth <= np.maximum(left, right).min(2))
        depth[~valid] = 0
        xyz = center + depth[:, :, None] * d
        side = enter.argmax(2)
        rgb = np.zeros((h, w, 3), "u1")
        for axis in range(3):
            selected = valid & (side == axis)
            points = xyz[selected]
            face = 2 * axis + (points[:, axis] > 0)
            u, v = (
                ((points[:, [(axis + 1) % 3, (axis + 2) % 3]] + 0.32) * 380)
                .astype(int)
                .T
            )
            rgb[selected] = texture[face * 256 + v, u]
        alpha = index / 48
        biased = center + np.array([0.155, 0.018, -0.025], "f") * alpha
        turn = cv2.Rodrigues(np.array([0, np.radians(5) * alpha, 0], "f"))[0]
        yield View(
            cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY),
            k,
            depth,
            rotation @ turn,
            biased,
            rgb,
            1.5,
            index,
        )


def main():
    cv2.setNumThreads(4)
    views = list(orbit())
    start = time.perf_counter()
    mesh, fixed = reconstruct(views, "high")

    def errors(v):
        return np.linalg.norm(v[-1].translation - v[0].translation), rotation_angle(
            v[-1].rotation.T @ v[0].rotation
        )

    before, after = errors(views), errors(fixed)
    surface = np.abs(np.abs(mesh.vertices[:, :3]) - [0.28, 0.25, 0.21]).min(1)
    print(
        {
            "synthetic": True,
            "seconds": round(time.perf_counter() - start, 2),
            "triangles": len(mesh.faces),
            "loops": mesh.loops,
            "initial_m_deg": before,
            "final_m_deg": after,
            "plane_p50_p95_mm": np.percentile(surface * 1000, [50, 95]),
        }
    )
    assert mesh.loops and after[0] < before[0] / 2 and after[1] < before[1] / 2
    assert len(mesh.faces) > 10000 and np.median(surface) < 0.02


if __name__ == "__main__":
    main()
