import base64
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
    gravity_up: np.ndarray | None = None
    acceleration: np.ndarray | None = None


def gravity_reference(command):
    """Validate an optional RGS3 gravity hint without delaying RGB capture."""
    seq, stamp, up = (command.get(name) for name in ("seq", "time_ns", "up"))
    if (
        type(seq) is not int
        or not 0 <= seq < 2**32
        or type(stamp) is not int
        or not 0 < stamp < 2**64
        or not isinstance(up, list)
        or len(up) != 3
        or any(type(x) not in (float, int) or not -1.05 <= x <= 1.05 for x in up)
    ):
        return None
    vector = np.asarray(up, "f")
    norm = np.linalg.norm(vector)
    if not 0.95 <= norm <= 1.05:
        return None
    return seq, stamp, vector / norm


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


RGB_HEADER = struct.Struct("<4sIQII4fI")


def decode_rgb(packet):
    if not RGB_HEADER.size < len(packet) <= MAX_PACKET:
        raise ValueError("RGS3 packet size")
    _, seq, ts, w, h, fx, fy, cx, cy, size = RGB_HEADER.unpack_from(packet)
    k = np.array((fx, fy, cx, cy), "f")
    if (
        not ts
        or min(w, h) < 64
        or max(w, h) > 4096
        or w * h > 4194304
        or size != len(packet) - RGB_HEADER.size
        or not np.isfinite(k).all()
        or min(fx, fy) < 0.1 * min(w, h)
        or max(fx, fy) > 1e5
        or not (0 <= cx < w and 0 <= cy < h)
    ):
        raise ValueError("RGS3 calibration or length")
    with Image.open(io.BytesIO(packet[RGB_HEADER.size :]), formats=["JPEG"]) as im:
        if im.size != (w, h):
            raise ValueError("JPEG dimensions")
        rgb = np.asarray(im.convert("RGB"))
    return seq, Frame(ts, rgb, None, None, k, None, None, None, "vision", rgb_time=ts)


def decode(packet):
    if packet[:4] == b"RGS3":
        return decode_rgb(packet)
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


def capture_reference(cmd, seq, rear):
    """Consume a single optional sidecar. A bad auxiliary image is never a primary."""
    if (
        not isinstance(cmd, dict)
        or cmd.get("type") != "capture"
        or rear.mode != "vision"
        or type(cmd.get("seq")) is not int
        or type(cmd.get("time_ns")) is not int
        or (cmd["seq"], cmd["time_ns"]) != (seq, rear.time)
    ):
        return None, None
    hint = gravity_reference(cmd)
    if hint:
        rear.gravity_up = hint[2]
    stamp, a = cmd.get("imu_time_ns"), cmd.get("accel")
    if (
        type(stamp) is int
        and stamp > 0
        and abs(stamp - rear.time) <= 50_000_000
        and isinstance(a, list)
        and len(a) == 3
        and all(type(x) in (int, float) and -10.25 <= x <= 10.25 for x in a)
        and 9.35 <= np.linalg.norm(a) <= 10.25
    ):
        rear.acceleration = np.asarray(a, "f")
    pair, image = cmd.get("pair"), cmd.get("front")
    if type(pair) is not int or not 0 < pair < 2**63:
        return None, None
    if not isinstance(image, str) or len(image) > 4 * ((2**20 + 2) // 3):
        return pair, None
    try:
        raw = base64.b64decode(image, validate=True)
        if not RGB_HEADER.size < len(raw) <= 2**20:
            return pair, None
        magic, n, ts, w, h = RGB_HEADER.unpack_from(raw)[:5]
        if (
            magic != b"RGS3"
            or n != seq
            or abs(ts - rear.time) > 20_000_000
            or max(w, h) > 1920
        ):
            return pair, None
        return pair, decode_rgb(raw)[1]
    except (ValueError, OSError, Image.DecompressionBombError):
        return pair, None
