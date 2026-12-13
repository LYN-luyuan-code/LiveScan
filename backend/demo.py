"""Synthetic RGB-D fixture. No device or sensor data."""

import io
import time

import numpy as np
from PIL import Image

from .protocol import HEADER


def packet(seq=1, raw=False, ts=None, shift=0.0):
    w, h = 256, 192
    f = 215.0
    v, u = np.indices((h, w))
    x = (u - w / 2) / f
    y = (v - h / 2) / f
    # Ray intersections with a wall, a floor and three spheres.
    z = np.full_like(x, 3.6)
    floor = 0.72 / np.maximum(y, 0.001)
    z = np.minimum(floor, z)
    tile = ((np.floor((x * z + shift) * 4) + np.floor(z * 4)) % 2) * 32
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[:] = [41, 68, 91]
    rgb[(u % 22 < 1) | (v % 22 < 1)] = [54, 88, 109]
    mask = floor < 3.6
    rgb[mask] = tile[mask, None] + [71, 99, 118]
    for cx, cy, cz, r, c in [
        (-0.53, 0.28, 2.45, 0.44, [23, 206, 178]),
        (0.37, 0.12, 2.62, 0.60, [81, 151, 255]),
        (0.06, 0.49, 1.86, 0.23, [250, 167, 80]),
    ]:
        dx = cx - shift
        a = x * x + y * y + 1
        b = x * dx + y * cy + cz
        disc = b * b - a * (dx * dx + cy * cy + cz * cz - r * r)
        t = (b - np.sqrt(np.maximum(disc, 0))) / a
        m = (disc >= 0) & (t < z)
        light = np.clip(
            0.44 + (-0.35 * (t * x - dx) - 0.58 * (t * y - cy) - 0.48 * (t - cz)) / r,
            0.22,
            1.15,
        )
        rgb[m] = np.minimum(255, light[m, None] * c)
        z[m] = t[m]
    jpg = io.BytesIO()
    Image.fromarray(rgb).save(jpg, "JPEG", quality=91)
    j = jpg.getvalue()
    depth = np.rint(z * 1000).astype("<u2").tobytes()
    conf = bytes([220]) * (w * h) if raw else b""
    k = [f, f, w / 2, h / 2]
    ts = ts or time.perf_counter_ns()
    return (
        HEADER.pack(
            b"RGS1",
            seq,
            ts,
            ts,
            ts,
            w,
            h,
            w,
            h,
            *k,
            *k,
            shift,
            0,
            0,
            0,
            0,
            0,
            1,
            len(j),
            len(depth),
            len(conf),
            2 if raw else 1,
        )
        + j
        + depth
        + conf
    )
