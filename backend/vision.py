"""Camera2 RGB-only odometry with bounded, re-localizable metric-depth keyframes."""

from collections import deque
from dataclasses import dataclass, replace

import cv2
import numpy as np

from .learned import learned_matches, similar_views
from .loop import LoopCorrection
from .tracking import Tracker, rotation_angle

AXES = np.diag(np.array([1, -1, -1], "f"))
RASTER_EDGES = {"fast": 224, "balanced": 320, "high": 384, "ultra": 448}


def initial_rotation(up_cv):
    up = AXES @ up_cv
    right = np.cross(up, [0, 0, 1])
    if np.linalg.norm(right) < 0.15:
        # Camera points almost vertically. Project its right axis instead.
        right = np.array([1, 0, 0], "f") - up * up[0]
    right /= np.linalg.norm(right)
    back = np.cross(right, up)
    return np.stack((right, up, back)).astype("f")


def lens(k):
    fx, fy, cx, cy = k
    return np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], "f")


def scale_lens(k, shape, target):
    scale = np.array(target[:2][::-1], "f") / np.array(shape[:2][::-1], "f")
    return np.r_[k[:2] * scale, (k[2:] + 0.5) * scale - 0.5].astype("f")


def sample(image, points):
    return cv2.remap(
        image, points.reshape(-1, 1, 2).astype("f"), None, cv2.INTER_LINEAR
    ).ravel()


def descriptor(gray):
    kp, desc = cv2.ORB_create(
        nfeatures=650, fastThreshold=12, edgeThreshold=14
    ).detectAndCompute(gray, None)
    return np.asarray([k.pt for k in kp], "f").reshape(-1, 2), desc


@dataclass
class Key:
    gray: np.ndarray
    k: np.ndarray
    depth: np.ndarray | None
    rotation: np.ndarray
    translation: np.ndarray
    corners: np.ndarray
    orb: tuple
    corner_xyz: np.ndarray
    learned: tuple | None = None
    group: int = 0


def lens_changed(key, k, shape):
    return key.gray.shape != shape or not np.allclose(key.k, k, rtol=0.025, atol=2)


def flow(key, gray, k, guess=None):
    # Normalize the new raster to the reference intrinsics. A zoom or lens
    # switch alone must not be interpreted as camera translation.
    transform = None
    target = gray
    if lens_changed(key, k, gray.shape):
        transform = lens(k) @ np.linalg.inv(lens(key.k))
        target = cv2.warpPerspective(
            gray,
            transform,
            key.gray.shape[::-1],
            flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR,
        )
        # Missing rays at a tighter focal length must not dominate the image
        # pyramid. They provide no correspondence and are masked below.
        overlap = cv2.warpPerspective(
            np.full(gray.shape, 255, "u1"),
            transform,
            key.gray.shape[::-1],
            flags=cv2.WARP_INVERSE_MAP | cv2.INTER_NEAREST,
        )
        target[overlap == 0] = key.gray[overlap == 0]
    opts = {"winSize": (21, 21), "maxLevel": 3, "criteria": (3, 15, 0.02)}
    a = key.corners
    initial = None
    if guess is not None and transform is None:
        guess_rotation, guess_position = guess
        basis = guess_rotation @ AXES
        relative = basis.T @ key.rotation @ AXES
        points = key.corner_xyz @ relative.T + basis.T @ (
            key.translation - guess_position
        )
        projected = points[:, :2] / np.maximum(points[:, 2:], 0.1) * k[:2] + k[2:]
        initial = np.ascontiguousarray(np.where(points[:, 2:] > 0.1, projected, a), "f")
        opts["flags"] = cv2.OPTFLOW_USE_INITIAL_FLOW
    b, ok, err = cv2.calcOpticalFlowPyrLK(key.gray, target, a, initial, **opts)
    if b is None:
        return None
    rev, back, _ = cv2.calcOpticalFlowPyrLK(
        target, key.gray, b, a.copy() if initial is not None else None, **opts
    )
    if rev is None:
        return None
    valid = (
        (ok.ravel() > 0)
        & (back.ravel() > 0)
        & (err.ravel() < 32)
        & (np.linalg.norm(a - rev, axis=1) < 1.2)
    )
    if transform is not None:
        origin = cv2.perspectiveTransform(a.reshape(-1, 1, 2), transform).reshape(-1, 2)
        b = cv2.perspectiveTransform(b.reshape(-1, 1, 2), transform).reshape(-1, 2)
        h, w = gray.shape
        for points in (origin, b):
            valid &= (
                (points[:, 0] >= 12)
                & (points[:, 0] < w - 12)
                & (points[:, 1] >= 12)
                & (points[:, 1] < h - 12)
            )
    return a[valid], b[valid], key.corner_xyz[valid]


def match(key, current):
    p, d = key.orb
    q, e = current
    if d is None or e is None or len(e) < 2:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d, e, k=2)
    good = [a for a, b in pairs if a.distance < 0.73 * b.distance and a.distance < 60]
    if len(good) < 22:
        return None
    return p[[m.queryIdx for m in good]], q[[m.trainIdx for m in good]]


def solve(key, correspondences, k, shape, *, learned=False):
    if correspondences is None:
        return None
    a, b = correspondences[:2]
    if len(a) < 18:
        return None
    if len(correspondences) != 3 and key.depth is None:
        return None
    h, w = shape
    inside = (b[:, 0] >= 1) & (b[:, 0] < w - 1) & (b[:, 1] >= 1) & (b[:, 1] < h - 1)
    xyz = (
        correspondences[2]
        if len(correspondences) == 3
        else unproject(a, sample(key.depth, a), key.k)
    )
    z = xyz[:, 2]
    valid = inside & (z > 0.2) & (z < 10)
    if np.count_nonzero(valid) < 18:
        return None
    a, b, xyz = a[valid], b[valid], xyz[valid]
    # With calibrated rays, static frames (including a zoom change) should
    # agree to subpixel accuracy. Avoid fitting motion to resampling noise.
    projected = (a - key.k[2:]) / key.k[:2] * k[:2] + k[2:]
    still = np.linalg.norm(projected - b, axis=1) < 0.95
    if (
        lens_changed(key, k, shape)
        and still.sum() >= max(35, 0.8 * len(a))
        and np.all(np.ptp(b[still], axis=0) >= np.array([w, h]) * 0.23)
    ):
        return np.eye(3, dtype="f"), np.zeros(3, "f"), b[still], xyz[still]
    K = lens(k)
    ok, r, t, ids = cv2.solvePnPRansac(
        xyz,
        b,
        K,
        None,
        iterationsCount=90,
        reprojectionError=2.4,
        confidence=0.998,
        flags=cv2.SOLVEPNP_EPNP,
    )
    required = max(30, 0.35 * len(a)) if learned else max(16, 0.5 * len(a))
    if not ok or ids is None or len(ids) < required:
        return None
    idx = ids.ravel()
    points = b[idx]
    if np.any(np.ptp(points, axis=0) < np.array([w, h]) * 0.23):
        return None
    r, t = cv2.solvePnPRefineLM(xyz[idx], points, K, None, r, t)
    R = cv2.Rodrigues(r)[0].astype("f")
    t = t.ravel().astype("f")
    q = xyz[idx] @ R.T + t
    if not np.isfinite(q).all() or np.any(q[:, 2] < 0.1):
        return None
    error = np.linalg.norm(q[:, :2] / q[:, 2:] * k[:2] + k[2:] - points, axis=1)
    if np.median(error) > 1.6:
        return None
    return R, t, points, q


def unproject(points, z, k):
    return (
        np.column_stack(((points - k[2:]) / k[:2], np.ones(len(points), "f")))
        * z[:, None]
    )


def rotation_only(key, gray, k, guess):
    """Check a short turn against raw image rays to avoid spurious baseline drift."""
    pairs = flow(key, gray, k, guess)
    if pairs is None or len(pairs[0]) < 100:
        return None
    old, pixels = pairs[:2]
    if np.any(np.ptp(pixels, axis=0) < np.array(gray.shape[::-1]) * 0.6):
        return None
    xyz = unproject(old, sample(key.depth, old), key.k)
    rays = xyz / np.maximum(0.001, np.linalg.norm(xyz, axis=1, keepdims=True))
    measured = unproject(pixels, np.ones(len(pixels), "f"), k)
    measured /= np.linalg.norm(measured, axis=1, keepdims=True)
    keep = xyz[:, 2] > 0.2
    for _ in range(2):
        u, _, vt = np.linalg.svd(measured[keep].T @ rays[keep])
        turn = u @ vt
        if np.linalg.det(turn) < 0:
            return None
        q = xyz @ turn.T
        error = np.linalg.norm(
            q[:, :2] / np.maximum(q[:, 2:], 0.1) * k[:2] + k[2:] - pixels, axis=1
        )
        keep = (error < 0.7) & (q[:, 2] > 0.2)
        if keep.mean() < 0.82:
            return None
    if np.median(error) > 0.32 or not 1.2 < rotation_angle(turn) < 12:
        return None
    return turn, np.zeros(3, "f"), pixels[keep], q[keep]


def camera_pose(key, result):
    R, t = result[:2]
    rotation = key.rotation @ AXES @ R.T @ AXES
    return rotation, key.translation - rotation @ AXES @ t


def world_landmarks(key, result):
    rotation, position = camera_pose(key, result)
    return result[3] @ (rotation @ AXES).T + position


def refine_coview(ref, primary, other, alternative, k):
    """Refine the current pose against two independently anchored keyframes."""
    rotation, position = camera_pose(ref, primary)
    other_rotation, other_position = camera_pose(other, alternative)
    if (
        np.linalg.norm(position - other_position) > 0.10
        or rotation_angle(rotation.T @ other_rotation) > 4.0
    ):
        return None
    # Balance keyframe influence. A very textured nearby view must not
    # overwhelm an older view that provides an independent drift constraint.
    count = min(250, len(primary[2]), len(alternative[2]))
    if count < 40:
        return None
    first = world_landmarks(ref, primary)
    second = world_landmarks(other, alternative)
    # Optimize in the primary optical frame, avoiding a Rodrigues singularity
    # near pi when the map's render axes oppose the CV optical axes.
    basis = ref.rotation @ AXES
    first = (first - ref.translation) @ basis
    second = (second - ref.translation) @ basis
    i = np.linspace(0, len(first) - 1, count, dtype=int)
    j = np.linspace(0, len(second) - 1, count, dtype=int)
    xyz = np.concatenate((first[i], second[j])).astype("f")
    pixels = np.concatenate((primary[2][i], alternative[2][j])).astype("f")
    K = lens(k)
    ok, r, t, ids = cv2.solvePnPRansac(
        xyz,
        pixels,
        K,
        None,
        iterationsCount=60,
        reprojectionError=2.8,
        confidence=0.995,
        flags=cv2.SOLVEPNP_EPNP,
    )
    if not ok or ids is None:
        return None
    ids = ids.ravel()
    if min((ids < count).sum(), (ids >= count).sum()) < 0.5 * count:
        return None
    r, t = cv2.solvePnPRefineLM(xyz[ids], pixels[ids], K, None, r, t)
    if not np.isfinite(r).all() or not np.isfinite(t).all():
        return None
    R = cv2.Rodrigues(r)[0].astype("f")
    t = t.ravel().astype("f")
    new_rotation, new_position = camera_pose(ref, (R, t))
    if (
        np.linalg.norm(new_position - position) > 0.075
        or rotation_angle(new_rotation.T @ rotation) > 3.0
    ):
        return None
    camera = first @ R.T + t
    if not np.isfinite(camera).all() or np.any(camera[:, 2] <= 0.1):
        return None
    error = np.linalg.norm(
        camera[:, :2] / camera[:, 2:] * k[:2] + k[2:] - primary[2], axis=1
    )
    if np.median(error) > 2.3:
        return None
    return R, t, primary[2], camera


@dataclass(frozen=True)
class DepthFit:
    scale: float
    count: int
    error: float
    inverse_bias: float = 0

    def apply(self, depth):
        if not self.inverse_bias:
            return depth * self.scale
        factor = 1 / np.clip(
            1 / self.scale + self.inverse_bias * depth, 1 / 1.8, 1 / 0.55
        )
        return depth * factor


def fit_scale(depth, result, shape, *, flexible=True):
    """Register the monocular prior to cross-frame 3D support."""
    uv, xyz = result[2:]
    expected = xyz[:, 2]
    reading = sample(
        depth, (uv + 0.5) * (np.array(depth.shape[::-1]) / shape[::-1]) - 0.5
    )
    ok = (reading > 0.15) & (reading < 12)
    if ok.sum() < 12:
        return None
    scale = float(np.median(expected[ok] / reading[ok]))
    reading, expected = reading[ok], expected[ok]
    err = np.abs(expected - scale * reading)
    scaled_error = err / expected
    relative = float(np.median(scaled_error))
    if 0.55 <= scale <= 1.8 and relative <= 0.14:
        return DepthFit(scale, len(expected), float(np.median(err)))
    if not flexible:
        return None
    # A monocular network can change its scale when a new surface fills the
    # view. Trust a larger *coherent* change only if it is measured on many
    # geometric inliers spread over both image axes.
    if (
        0.38 <= scale <= 2.7
        and len(expected) >= 30
        and relative <= 0.065
        and np.quantile(scaled_error, 0.8) <= 0.13
        and np.all(np.ptp(uv[ok], axis=0) >= 0.25 * np.array(shape[::-1]))
    ):
        return DepthFit(scale, len(expected), float(np.median(err)))
    # A viewpoint change can bias inferred near and far depths differently.
    # Use a robust inverse-depth affine calibration only when the 3D support
    # spans enough of the image and depth range to determine both parameters.
    if len(expected) < 60 or not 0.5 < scale < 1.9:
        return None
    if np.any(np.ptp(uv[ok], axis=0) < 0.36 * np.array(shape[::-1])):
        return None
    if np.quantile(reading, 0.85) < 1.32 * np.quantile(reading, 0.15):
        return None
    inverse = 1 / reading
    target = 1 / expected
    matrix = np.column_stack((inverse, np.ones(len(inverse), "f"))) / target[:, None]
    weights = np.ones(len(inverse), "f")
    for _ in range(4):
        slope, bias = np.linalg.lstsq(matrix * weights[:, None], weights, rcond=None)[0]
        residual = np.abs(matrix @ [slope, bias] - 1)
        weights = np.sqrt(np.minimum(1, 0.09 / np.maximum(residual, 0.001)))
    if not 0.55 <= slope <= 1.88 or abs(bias) > 0.40 * float(np.median(target)):
        return None
    model = DepthFit(1 / float(slope), len(expected), 0, float(bias))
    error = np.abs(model.apply(reading) - expected)
    scaled = error / expected
    if np.median(scaled) > min(0.11, 0.75 * relative) or np.mean(scaled < 0.18) < 0.72:
        return None
    return replace(model, error=float(np.median(error)))


def partial_depth(depth, result, shape):
    """Use local 3D support when a single calibration cannot fit the view."""
    uv, xyz = result[2:]
    if len(uv) < 36 or np.any(np.ptp(uv, axis=0) < 0.28 * np.array(shape[::-1])):
        return None
    size = np.array(depth.shape[::-1])
    pixels = (uv + 0.5) * (size / shape[::-1]) - 0.5
    reading = sample(depth, pixels)
    expected = xyz[:, 2]
    valid = (reading > 0.16) & (expected > 0.2) & (expected < 8)
    ratio = np.divide(expected, reading, out=np.zeros_like(expected), where=valid)
    valid &= (ratio >= 0.35) & (ratio <= 3.8)
    if valid.sum() < 32:
        return None
    ratio, reading, pixels = ratio[valid], reading[valid], pixels[valid]
    log_ratio = np.log(ratio)
    center = float(np.median(log_ratio))
    keep = np.abs(log_ratio - center) < 0.39
    if keep.sum() < 32:
        return None
    x, y = np.clip(np.rint(pixels[keep]), 0, size - 1).astype(int).T
    values = log_ratio[keep] - center
    # A local estimate needs several witnesses. Fit in log-depth so the
    # checks have the same meaning on close and distant surfaces.
    fields = np.zeros((*depth.shape, 4), "f")
    np.add.at(
        fields,
        (y, x),
        np.column_stack(
            (np.ones(len(x), "f"), values, values**2, np.log(reading[keep]))
        ),
    )
    sigma = 0.037 * max(depth.shape)
    density, weighted, square, mean_depth = cv2.GaussianBlur(
        fields, (0, 0), sigma
    ).transpose(2, 0, 1)
    weight = np.maximum(density, 1e-8)
    correction = weighted / weight
    spread = np.maximum(0, square / weight - correction**2)
    supported = (
        (density > 1.6 / (2 * np.pi * sigma**2))
        & (spread < 0.085**2)
        & (np.abs(np.log(np.maximum(depth, 0.16)) - mean_depth / weight) < 0.30)
    )
    if np.count_nonzero(supported) < max(240, 0.015 * depth.size):
        return None
    # Outside the mask depth is used only to seed visual tracking features.
    # It has zero confidence in the fusion raster.
    reg = np.where(supported, correction, 0)
    aligned = depth * np.exp(center + reg)
    error = float(np.median(np.abs(expected[valid] - sample(aligned, pixels))))
    return aligned, supported, DepthFit(float(np.exp(center)), int(keep.sum()), error)


def constrain(key, R, t, k, shape, z):
    """Reproject fresh depth into the fixed reference. Reject depth steps."""
    kk = scale_lens(k, shape, z.shape)
    v, u = np.indices(z.shape, dtype="f")
    x = (u - kk[2]) / kk[0]
    y = (v - kk[3]) / kk[1]
    M = lens(key.k) @ R.T
    shift = -M @ t
    rays = [M[i, 0] * x + M[i, 1] * y + M[i, 2] for i in range(3)]
    q = rays[2] * z + shift[2]
    inv = 1 / np.maximum(0.1, q)
    prev = cv2.remap(
        key.depth,
        (rays[0] * z + shift[0]) * inv,
        (rays[1] * z + shift[1]) * inv,
        cv2.INTER_LINEAR,
    )
    dz = (prev - q) / np.maximum(0.5, rays[2])
    compatible = (
        (prev > 0.2)
        & (q > 0.2)
        & (rays[2] > 0.5)
        & (np.abs(dz) < np.minimum(0.20, 0.022 + 0.065 * z))
    )
    return np.where(compatible, z + 0.88 * dz, z)


def preserve_landmarks(corners, depth, k, uv, xyz):
    """Carry well-supported 3D anchors across keyframes, then fill open areas."""
    candidates = corners.reshape(-1, 2)
    if uv is None:
        return candidates, unproject(candidates, sample(depth, candidates), k)
    expected = xyz[:, 2]
    reading = sample(depth, uv)
    consistent = (expected > 0.2) & (np.abs(reading - expected) < 0.10 * expected)
    uv, xyz = uv[consistent], xyz[consistent]
    # A bounded grid keeps anchors distributed even if the camera is scanning
    # a highly textured patch. Keep space for independent new features.
    grid_width = (depth.shape[1] + 7) // 8
    cells = (uv // 8).astype(int)
    cells = cells[:, 0] + grid_width * cells[:, 1]
    _, indices = np.unique(cells, return_index=True)
    indices = np.sort(indices)[:320]
    accepted, anchors = uv[indices], xyz[indices]
    xy = (candidates // 8).astype(int)
    fresh = ~np.isin(xy[:, 0] + grid_width * xy[:, 1], cells[indices])
    candidates = candidates[fresh][: 480 - len(accepted)]
    return (
        np.concatenate((np.asarray(accepted, "f").reshape(-1, 2), candidates)),
        np.concatenate(
            (
                anchors,
                unproject(candidates, sample(depth, candidates), k)
                if len(candidates)
                else np.empty((0, 3), "f"),
            )
        ),
    )


class VisionTracker(Tracker):
    def __init__(self, network, executor=None, quality="balanced"):
        super().__init__()
        self.network = network
        self.infer_calibrated = getattr(network, "infer_calibrated", None)
        self.flexible_depth = getattr(network, "model_name", None) == "metric3d-v2"
        self.executor = executor
        self.keys = deque(maxlen=40)
        self.places = deque(maxlen=96)
        self.first_key = None
        self.neural = getattr(network, "features", None)
        self.active = None
        self.recent = None
        self.tick = 0
        self.group = 0
        self.last_correction = 0
        self.loop_events = 0
        self.loop_merged_total = 0
        self.pending_loop = None
        self.loop_candidate = None
        self.prior_pose = None
        self.bridge = None
        self.level_source = "camera"
        self.inertial_up = None
        self.quality = quality
        self.raster_edge = RASTER_EDGES[quality]
        self.clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    def new_geometry(self, quality):
        """Clear map repair evidence while preserving the tracked coordinate system."""
        self.quality = quality
        self.raster_edge = RASTER_EDGES[quality]
        self.pending_loop = self.loop_candidate = None
        self.last_correction = self.group
        self.loop_events = self.loop_merged_total = 0
        self.status.update(
            loop_moved=0,
            loop_merged=0,
            loop_events=0,
            loop_merged_total=0,
            front_state="off",
            front_samples=0,
            front_frames=0,
            front_skew_ms=None,
        )

    def align(self, f, *, live=False, dual=False):
        if f.time <= self.last_time:
            raise ValueError("stale RGB image")
        self.last_time = f.time
        self.tick += 1
        self.loop_candidate = None
        if (
            self.pending_loop is not None
            and f.time - self.pending_loop[0] > 550_000_000
        ):
            self.pending_loop = None
        self.reacquired = self.status.get("alignment") == "hold"
        self.status = {
            "alignment": "vision",
            "frame_version": 3,
            "features": 0,
            "matches": 0,
            "reason": "",
            "focal_px": f.kr[:2].tolist(),
            "depth_focal_px": None,
            "depth_age_ms": None,
            "residual_mm": None,
            "depth_scale": 1.0,
            "depth_checks": 0,
            "level_source": self.level_source,
            "imu_state": "hold" if f.acceleration is not None else "off",
            "imu_correction_deg": 0.0,
            "feature_engine": "xfeat" if self.neural else "orb",
            "coview_matches": 0,
            "revisit_matches": 0,
            "ai_matches": 0,
            "loop_moved": 0,
            "loop_merged": 0,
            "loop_events": self.loop_events,
            "loop_merged_total": self.loop_merged_total,
            "motion_matches": 0,
            "depth_partial": False,
            "depth_model": getattr(self.network, "model_name", ""),
        }
        rgb = f.rgb
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        mean, dev = cv2.meanStdDev(gray)
        light = float(mean[0, 0])
        self.low_light = light < 45
        if light < 4 or (light < 20 and dev[0, 0] < 3):
            return self._hold("dark")
        if dev[0, 0] < 2:
            return self._hold("texture")
        if light < 72:
            gain = min(5.0, 100.0 / max(light, 1))
            lut = np.clip(np.arange(256) * gain, 0, 255).astype("u1")
            rgb = cv2.LUT(rgb, lut)
            gray = cv2.LUT(gray, lut)
        # Overlap CUDA depth with CPU tracking. Join even after a rejected
        # pose so a lost camera cannot build an inference backlog.
        future = (
            self.executor.submit(self.predict_depth, rgb, f.kr)
            if self.executor
            else None
        )
        try:
            return self._solve(f, gray, rgb, future, dual)
        except cv2.error:
            return self._hold("lost")
        finally:
            if future and not future.cancel():
                future.exception()

    def predict_depth(self, rgb, intrinsics):
        if self.infer_calibrated is not None:
            return self.infer_calibrated(rgb, intrinsics, quality=self.quality)
        return self.network.infer(rgb, quality=self.quality)

    def assess_depth(self, depth, result, shape):
        return fit_scale(depth, result, shape, flexible=self.flexible_depth)

    def extract_learned(self, gray):
        if self.neural is None:
            return None
        try:
            return self.neural.extract(gray)
        except Exception:  # noqa: BLE001 - ORT/provider errors allow geometric fallback
            self.neural = None
            self.status["feature_engine"] = "orb"
            return None

    def check_loop(self, anchor, old_rotation, old_position, rotation, position):
        """Require the same old view to explain the drift on adjacent frames."""
        first = max(anchor.group, self.group - 12, self.last_correction)
        if self.group - first < 4 or self.recent is None:
            return False
        turn = rotation @ old_rotation.T
        prior_guess = (
            turn @ self.recent.rotation,
            position + turn @ (self.recent.translation - old_position),
        )
        prior = solve(
            anchor,
            flow(anchor, self.recent.gray, self.recent.k, prior_guess),
            self.recent.k,
            self.recent.gray.shape,
        )
        if prior is None or len(prior[2]) < 50:
            return False
        prev_rotation, prev_position = camera_pose(anchor, prior)
        prior_turn = prev_rotation @ self.recent.rotation.T
        predicted = prev_position + prior_turn @ (
            old_position - self.recent.translation
        )
        if (
            np.linalg.norm(predicted - position) > 0.055
            or rotation_angle(prior_turn.T @ turn) > 3
        ):
            return False
        if np.linalg.norm(position - old_position) < 0.45 and rotation_angle(turn) < 10:
            self.loop_candidate = LoopCorrection.between(
                first,
                self.group,
                old_rotation,
                old_position,
                rotation,
                position,
            )
        return True

    def corrected(self, correction, moved, merged):
        """Keep old reference poses and rendered trajectory in the same map."""
        self.last_correction = correction.last
        self.loop_events += 1
        self.loop_merged_total += merged
        self.status.update(
            loop_moved=moved,
            loop_merged=merged,
            loop_events=self.loop_events,
            loop_merged_total=self.loop_merged_total,
        )
        self.pending_loop = None
        self.prior_pose = None
        keys = list(self.keys)
        references = {id(key): key for key in (*self.places, *keys)}
        for key in references.values():
            if correction.first < key.group <= correction.last:
                rotation, offset = correction.transform(key.group)
                key.rotation = rotation @ key.rotation
                key.translation = rotation @ key.translation + offset
        self.trail.clear()
        self.trail.extend(key.translation.copy() for key in keys[-40:])
        grid_y = self.rig["grid_y"]
        self.rig = None
        self.update_rig(self.previous)
        self.rig["grid_y"] = grid_y

    def predict_pose(self, stamp):
        previous, prior = self.previous, self.prior_pose
        if previous is None or prior is None:
            return None
        dt, ahead = previous.time - prior.time, stamp - previous.time
        if not 5_000_000 < dt < 230_000_000 or not 0 < ahead < 250_000_000:
            return None
        factor = float(np.clip(ahead / dt, 0.25, 2.5))
        shift = factor * (previous.translation - prior.translation)
        rvec = factor * cv2.Rodrigues(previous.rotation @ prior.rotation.T)[0]
        if np.linalg.norm(shift) > 0.28 or np.linalg.norm(rvec) > np.radians(28):
            return None
        return cv2.Rodrigues(rvec)[0] @ previous.rotation, previous.translation + shift

    def keep_visual_bridge(self, f, gray, k, position, rotation, result):
        """Follow already verified 3D features through a short depth failure."""
        if (
            self.previous is None
            or f.time - self.previous.time > 650_000_000
            or len(result[2]) < 30
            or np.linalg.norm(position - self.previous.translation) > 0.32
            or rotation_angle(rotation.T @ self.previous.rotation) > 30
        ):
            return
        self.bridge = (
            f.time,
            Key(gray, k, None, rotation, position, result[2], (None, None), result[3]),
        )

    def neural_pose(self, ref, result, current, k, gray, depth):
        shape = gray.shape
        if current is None or len(current[0]) < 40:
            return ref, result
        rotation, position = (
            camera_pose(ref, result)
            if result is not None
            else (self.previous.rotation, self.previous.translation)
        )
        keys = list(
            {
                id(key): key
                for key in (*self.places, *self.keys, self.first_key)
                if key is not None
            }.values()
        )
        candidates = [key for key in keys if key is not ref and key.learned is not None]
        if result is None and ref.learned is not None:
            candidates.append(ref)
        candidates.sort(
            key=lambda key: (
                np.linalg.norm(key.translation - position)
                + 0.7 * np.linalg.norm(key.rotation[:, 2] - rotation[:, 2])
            )
        )
        if result is not None:
            global_keys = []
            if self.tick % 24 == 0:
                oldest = [key for key in candidates if key.group <= self.group - 8]
                global_keys = similar_views(oldest, current)
            candidates = [
                key
                for key in candidates
                if np.linalg.norm(key.translation - position) < 0.8
                and rotation_angle(rotation.T @ key.rotation) < 40
                and (
                    np.linalg.norm(key.translation - ref.translation) > 0.075
                    or rotation_angle(ref.rotation.T @ key.rotation) > 7
                )
            ][:4]
            chosen = {id(key) for key in global_keys}
            candidates = global_keys + [
                key for key in candidates if id(key) not in chosen
            ]
            if ref.learned is not None:
                candidates.append(ref)
        else:
            candidates = candidates[:6] + similar_views(
                candidates[6:], current, limit=5
            )
        for key in candidates:
            matches = learned_matches(key.learned, current)
            alt = solve(key, matches, k, shape, learned=True)
            if alt is None or len(alt[2]) < (50 if result is not None else 38):
                continue
            if result is not None:
                refined = refine_coview(ref, result, key, alt, k)
                if (
                    refined is not None
                    and self.assess_depth(depth, refined, shape) is not None
                ):
                    if key is not ref:
                        self.status["coview_matches"] = len(alt[2])
                    self.status["ai_matches"] = len(alt[2])
                    return ref, refined
                # A verified revisit can correct drift beyond the local joint
                # solver's trust region. Require a second, independent flow
                # estimate and an overlapping earlier viewpoint.
                if (
                    key is not ref
                    and len(alt[2]) >= 100
                    and np.linalg.norm(alt[1]) < 0.42
                    and rotation_angle(alt[0]) < 24
                ):
                    r, p = camera_pose(key, alt)
                    displacement = np.linalg.norm(position - p)
                    turn = rotation_angle(rotation.T @ r)
                    old = self.group - key.group >= 8
                    near = 0.075 < displacement < 0.30 and turn < 8
                    if (
                        near or (old and (displacement > 0.075 or turn > 4))
                    ) and self.assess_depth(depth, alt, shape) is not None:
                        check = solve(key, flow(key, gray, k, (r, p)), k, shape)
                        if check is not None and len(check[2]) >= 45:
                            rc, pc = camera_pose(key, check)
                            if (
                                np.linalg.norm(pc - p) < 0.04
                                and rotation_angle(rc.T @ r) < 2.5
                                and self.assess_depth(depth, check, shape) is not None
                            ):
                                verified = self.check_loop(
                                    key, rotation, position, rc, pc
                                )
                                if not near and not verified:
                                    continue
                                self.reacquired = True
                                self.status["revisit_matches"] = len(alt[2])
                                self.status["ai_matches"] = len(alt[2])
                                return key, check
            else:
                r, p = camera_pose(key, alt)
                # High-coverage geometrically verified matches can relocalize
                # a lost camera. Distant ambiguous jumps require more evidence.
                jump = (
                    np.linalg.norm(p - position) > 0.5
                    or rotation_angle(r.T @ rotation) > 32
                )
                if self.assess_depth(depth, alt, shape) is None or (
                    jump and (len(alt[2]) < 100 or np.linalg.norm(alt[1]) > 0.25)
                ):
                    continue
                if jump:
                    check = solve(key, flow(key, gray, k), k, shape)
                    if check is None or len(check[2]) < 45:
                        continue
                    rc, pc = camera_pose(key, check)
                    if (
                        np.linalg.norm(pc - p) > 0.08
                        or rotation_angle(rc.T @ r) > 4
                        or self.assess_depth(depth, check, shape) is None
                    ):
                        continue
                    alt = check
                self.status["revisit_matches"] = len(alt[2])
                self.status["ai_matches"] = len(alt[2])
                self.reacquired = True
                return key, alt
        return ref, result

    def correct_tilt(self, f, rotation, first):
        """Bounded roll/pitch prior on a verified pose. Never translate or rebase a map."""
        up = f.gravity_up if first else None
        accel = f.acceleration
        if accel is not None:
            norm = np.linalg.norm(accel)
            if 9.35 <= norm <= 10.25:
                accel = accel / norm
            else:
                accel = None
        if up is not None or (first and accel is not None):
            rotation = initial_rotation(up if up is not None else accel)
            self.level_source = "gravity" if up is not None else "accel"
            self.status["level_source"] = self.level_source
            self.inertial_up = np.array([0, 1, 0], "f")
        if accel is None:
            return rotation
        observed = rotation @ AXES @ accel
        if self.inertial_up is None:
            # Late sensor availability establishes a reference in the original map.
            self.inertial_up = observed
        axis = np.cross(observed, self.inertial_up)
        sine = np.linalg.norm(axis)
        angle = np.arctan2(sine, np.dot(observed, self.inertial_up))
        if angle > np.radians(7):
            return rotation
        self.status["imu_state"] = "active"
        if first or sine < 1e-5:
            return rotation
        step = min(0.12 * angle, np.radians(0.25))
        self.status["imu_correction_deg"] = round(float(np.degrees(step)), 4)
        return cv2.Rodrigues((axis * (step / sine)).astype("f"))[0] @ rotation

    def _solve(self, f, gray, rgb, future, dual=False):
        h, w = gray.shape
        k = f.kr
        if max(h, w) > 512:
            ratio = 512 / max(h, w)
            gray = cv2.resize(
                gray, (round(w * ratio), round(h * ratio)), interpolation=cv2.INTER_AREA
            )
            k = scale_lens(k, (h, w), gray.shape)
        gray = self.clahe.apply(cv2.GaussianBlur(gray, (3, 3), 0.6))
        corners = cv2.goodFeaturesToTrack(gray, 480, 0.012, 7, blockSize=5)
        if corners is None or len(corners) < 24:
            return self._hold("texture")
        self.status["features"] = len(corners)
        ref = self.active
        rotation = np.eye(3, dtype="f")
        position = np.zeros(3, "f")
        orb = None
        neural = None
        depth = None
        renew = ref is None
        if ref is not None:
            changed = lens_changed(ref, k, gray.shape)
            correspondence = flow(ref, gray, k)
            result = solve(ref, correspondence, k, gray.shape)
            if result is None and correspondence is not None:
                # Carried anchors can become inconsistent after a large
                # occlusion. Retry with the reference's latest dense depths.
                result = solve(ref, correspondence[:2], k, gray.shape)
            # Large baselines can defeat direct keyframe flow. Bridge the
            # gap from the last accepted frame before attempting retrieval.
            if result is None and self.recent is not None and ref is not self.recent:
                ref = self.recent
                result = solve(ref, flow(ref, gray, k), k, gray.shape)
                renew = True
            if result is None and self.recent is not None:
                prediction = self.predict_pose(f.time)
                if prediction is not None and not lens_changed(
                    self.recent, k, gray.shape
                ):
                    motion = solve(
                        self.recent,
                        flow(self.recent, gray, k, prediction),
                        k,
                        gray.shape,
                    )
                    if motion is not None and len(motion[2]) >= 45:
                        ref, result = self.recent, motion
                        renew = True
                        self.status["motion_matches"] = len(motion[2])
            if result is None and self.bridge is not None:
                stamp, key = self.bridge
                if f.time - stamp < 200_000_000 and not lens_changed(
                    key, k, gray.shape
                ):
                    bridged = solve(key, flow(key, gray, k), k, gray.shape)
                    if bridged is not None and len(bridged[2]) >= 40:
                        ref, result = key, bridged
                        renew = True
            if self.neural and (
                result is None
                or (
                    not self.low_light
                    and self.tick % (8 if self.quality != "fast" else 12) == 0
                )
            ):
                neural = self.extract_learned(gray)
                old_ref = ref
                try:
                    depth = future.result() if future else self.predict_depth(rgb, f.kr)
                except Exception:  # noqa: BLE001 - inference failure
                    return self._hold("lost")
                ref, result = self.neural_pose(ref, result, neural, k, gray, depth)
                renew |= ref is not old_ref
            # Match against earlier independent views on a revisit or loss.
            if result is None or (
                len(self.keys) > 1
                and self.tick % 12 == 0
                and not self.status["coview_matches"]
                and not self.status["revisit_matches"]
            ):
                orb = descriptor(gray)
                for key in list(self.keys)[-20:]:
                    if result is not None and key is ref:
                        break
                    alt = solve(key, match(key, orb), k, gray.shape)
                    if alt is None:
                        continue
                    if result is not None:
                        # Accept loop corrections only near a known viewpoint.
                        if (
                            len(alt[2]) < 70
                            or np.linalg.norm(alt[1]) > 0.14
                            or rotation_angle(alt[0]) > 12
                        ):
                            continue
                        refined = solve(key, flow(key, gray, k), k, gray.shape)
                        if (
                            refined is None
                            or np.linalg.norm(refined[1] - alt[1]) > 0.045
                        ):
                            continue
                        alt = refined
                    # A distant re-localization must be supported by many
                    # inliers, otherwise repeated patterns can jump the map.
                    if result is None and len(alt[2]) < 28:
                        continue
                    self.reacquired |= result is None
                    ref, result = key, alt
                    break
            if result is None:
                return self._hold("lost")
            if (
                dual
                and not self.reacquired
                and self.recent is not None
                and not changed
                and not self.status["revisit_matches"]
                and self.loop_candidate is None
            ):
                turn = rotation_only(self.recent, gray, k, self.predict_pose(f.time))
                if turn is not None:
                    ref, result = self.recent, turn
                    renew = rotation_angle(self.keys[-1].rotation.T @ ref.rotation) > 10
            R, t, uv, landmarks = result
            self.status["matches"] = len(uv)
            rotation = ref.rotation @ AXES @ R.T @ AXES
            position = ref.translation - rotation @ AXES @ t
            if not self.reacquired and (
                np.linalg.norm(position - self.previous.translation) > 0.5
                or rotation_angle(rotation.T @ self.previous.rotation) > 32
            ):
                return self._hold("motion")
            renew = (
                renew
                or changed
                or (
                    np.linalg.norm(t) > 0.18
                    or rotation_angle(R) > 13
                    or len(uv) < 0.32 * len(ref.corners)
                )
            )
            self.reacquired |= changed
        try:
            z = (
                depth
                if depth is not None
                else (future.result() if future else self.predict_depth(rgb, f.kr))
            )
        except Exception:  # noqa: BLE001 - runtime-specific ONNX exceptions
            return self._hold("lost")
        # Use a single bounded raster, including on CPU, without stretching rays.
        edge = min(self.raster_edge, max(z.shape))
        size = tuple(max(32, round(a * edge / max(w, h))) for a in (w, h))
        z = cv2.resize(z, size, interpolation=cv2.INTER_LINEAR)
        support = None
        if ref is not None:
            fit = self.assess_depth(z, result, gray.shape)
            if fit is None:
                estimates = (
                    partial_depth(z, result, gray.shape)
                    if self.flexible_depth
                    else None
                )
                if estimates is None:
                    self.keep_visual_bridge(f, gray, k, position, rotation, result)
                    return self._hold("lost")
                z, support, fit = estimates
                self.status["depth_partial"] = True
            else:
                z = fit.apply(z)
            self.status.update(
                depth_scale=round(fit.scale, 4),
                depth_checks=fit.count,
                residual_mm=round(fit.error * 1000, 1),
            )
            if ref.depth is not None:
                z = constrain(ref, R, t, k, gray.shape, z)
        valid = (z >= 0.2) & (z <= 8.0)
        if support is not None:
            valid &= support
        if valid.sum() < 150:
            return self._hold("lost")
        rotation = self.correct_tilt(f, rotation, ref is None)
        dense = cv2.resize(z, gray.shape[::-1])
        points, anchors = preserve_landmarks(
            corners,
            dense,
            k,
            uv if ref is not None else None,
            landmarks if ref is not None else None,
        )
        if renew and neural is None:
            neural = self.extract_learned(gray)
        if renew:
            self.group += 1
        self.recent = Key(
            gray,
            k,
            dense,
            rotation,
            position,
            points,
            orb or (descriptor(gray) if renew else (None, None)),
            anchors,
            neural if renew else None,
            self.group,
        )
        if renew:
            ref = self.recent
            self.keys.append(ref)
            if self.first_key is None:
                self.first_key = ref
            if ref.learned is not None and all(
                np.linalg.norm(key.translation - ref.translation) > 0.32
                or rotation_angle(key.rotation.T @ ref.rotation) > 19
                for key in self.places
            ):
                self.places.append(ref)
        self.active = ref
        kd = scale_lens(f.kr, rgb.shape, z.shape)
        self.status["depth_focal_px"] = kd[:2].tolist()
        result = replace(
            f,
            rgb=rgb,
            depth=np.where(valid, np.rint(z * 1000), 0).astype("<u2"),
            confidence=np.where(valid, 112 if support is not None else 128, 0).astype(
                "u1"
            ),
            kd=kd,
            translation=position,
            rotation=rotation,
            depth_time=f.time,
        )
        self.update_rig(result)
        self.prior_pose = self.previous if not self.reacquired else None
        self.previous = result
        self.bridge = None
        if self.loop_candidate is not None:
            self.pending_loop = (f.time, self.loop_candidate)
        return result
