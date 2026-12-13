import io
import struct
from dataclasses import dataclass

import numpy as np
from PIL import Image

HEADER = struct.Struct("<4sI3Q4I15f4I")
ANCHOR = struct.Struct("<QQ7fI")
FEATURE = np.dtype([("id", "<u4"), ("xyz", "<f4", (3,)), ("confidence", "<f4")])
MAX_PACKET = 12 * 1024 * 1024


@dataclass
class Frame:
    time: int
    rgb: np.ndarray
    depth: np.ndarray | None
    confidence: np.ndarray | None
    kr: np.ndarray
    kd: np.ndarray
    translation: np.ndarray
    rotation: np.ndarray
    mode: str
    anchor_id: int = 0
    features: np.ndarray | None = None
    cloud_time: int = 0
    depth_time: int = 0
    rgb_time: int = 0


def quaternion(q):
    norm = np.linalg.norm(q)
    if not 0.95 < norm < 1.05:
        raise ValueError("quaternion")
    x, y, z, s = q / norm
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * s), 2 * (x * z + y * s)],
            [2 * (x * y + z * s), 1 - 2 * (x * x + z * z), 2 * (y * z - x * s)],
            [2 * (x * z - y * s), 2 * (y * z + x * s), 1 - 2 * (x * x + y * y)],
        ],
        "f",
    )


def decode(packet):
    if not HEADER.size <= len(packet) <= MAX_PACKET:
        raise ValueError("packet size")
    magic, seq, ts, rt, dt, w, h, a, b, *rest = HEADER.unpack_from(packet)
    v2 = magic == b"RGS2"
    if (
        magic not in (b"RGS1", b"RGS2")
        or not ts
        or not rt
        or abs(ts - rt) > (10_000_000 if v2 else 33_000_000)
    ):
        raise ValueError("version or RGB time")
    offset = HEADER.size
    anchor_id = cloud_time = count = 0
    features = None
    if v2:
        if len(packet) < offset + ANCHOR.size:
            raise ValueError("short extension")
        anchor_id, cloud_time, *transform, count = ANCHOR.unpack_from(packet, offset)
        offset += ANCHOR.size
        if (
            not anchor_id
            or count > 1024
            or (not count and cloud_time)
            or (count and (not cloud_time or abs(ts - cloud_time) > 150_000_000))
        ):
            raise ValueError("anchor or cloud time")
        pose = np.asarray(transform, "f")
        if not np.isfinite(pose).all() or np.abs(pose[:3]).max() > 1000:
            raise ValueError("invalid anchor")
        basis = quaternion(pose[3:])
    jl, dl, cl, flags = rest[15:]
    if (
        w < 1
        or h < 1
        or w * h > 4194304
        or max(w, h) > 4096
        or a * b > 1048576
        or max(a, b) > 2048
    ):
        raise ValueError("dimensions")
    if (
        offset + jl + dl + cl + count * FEATURE.itemsize != len(packet)
        or jl == 0
        or flags > (3 if v2 else 2)
    ):
        raise ValueError("payload")
    if flags:
        if (
            not a * b
            or not dt
            or abs(dt - ts) > (12_000_000 if v2 else 50_000_000)
            or dl != a * b * 2
            or cl != (a * b if flags >= 2 else 0)
        ):
            raise ValueError("depth format or time")
    elif a or b or dt or dl or cl:
        raise ValueError("unexpected depth")
    f = np.array(rest[:15], dtype=np.float32)
    kr, kd, t, q = np.split(f, [4, 8, 11])
    if (
        not np.isfinite(f).all()
        or np.abs(f).max() > 1e5
        or min(kr[:2]) < 1
        or (flags and min(kd[:2]) < 1)
        or np.abs(t).max() > 1000
    ):
        raise ValueError("calibration or pose")
    rot = quaternion(q)
    p = offset + jl
    if v2:
        t = basis.T @ (t - pose[:3])
        rot = basis.T @ rot
        if count:
            features = np.frombuffer(packet, FEATURE, count, p + dl + cl).copy()
            positions = features["xyz"]
            conf = features["confidence"]
            if (
                not np.isfinite(positions).all()
                or np.abs(positions).max() > 1000
                or not np.isfinite(conf).all()
                or conf.min() < 0
                or conf.max() > 1
                or len(np.unique(features["id"])) != count
            ):
                raise ValueError("invalid feature records")
            positions[:] = (positions - pose[:3]) @ basis
    with Image.open(io.BytesIO(packet[offset:p]), formats=["JPEG"]) as im:
        if im.size != (w, h):
            raise ValueError("JPEG dimensions")
        rgb = np.asarray(im.convert("RGB"))
    depth = np.frombuffer(packet, "<u2", a * b, p).reshape(b, a) if dl else None
    conf = np.frombuffer(packet, "u1", a * b, p + dl).reshape(b, a) if cl else None
    return seq, Frame(
        ts,
        rgb,
        depth,
        conf,
        kr,
        kd,
        t,
        rot,
        ("rgb", "depth", "raw", "hybrid")[flags],
        anchor_id,
        features,
        cloud_time,
        dt,
        rt,
    )
