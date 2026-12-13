"""Rigid alignment of anchor-local ARCore frames. All distances are metres."""

from collections import deque
from dataclasses import replace

import numpy as np

from . import native
from .protocol import FEATURE

IDENTITY = np.eye(3, dtype="f")
ZERO = np.zeros(3, dtype="f")


def rotation_angle(matrix):
    return np.degrees(np.arccos(np.clip((np.trace(matrix) - 1) * 0.5, -1, 1)))


def rigid(src, dst, weights):
    """Weighted Kabsch fit, allowing rotations but never reflections or scaling."""
    w = weights / weights.sum()
    a = w @ src
    b = w @ dst
    u, singular, vt = np.linalg.svd(((src - a) * w[:, None]).T @ (dst - b))
    r = vt.T @ u.T
    if np.linalg.det(r) < 0:
        vt[-1] *= -1
        r = vt.T @ u.T
    return r, b - r @ a, singular


def fit_tracks(src, dst, weights):
    """Reject independently moving/unstable tracks before refining the fit."""
    delta = dst - src
    # Initial robust translation consensus; tolerate small rotational residuals.
    centre = np.median(delta, axis=0)
    err = np.linalg.norm(delta - centre, axis=1)
    keep = err < np.clip(3 * np.median(err), 0.025, 0.18)
    required = max(6, int(np.ceil(len(src) * 0.58)))
    for radius in (0.065, 0.035, 0.035):
        if keep.sum() < required:
            return None
        r, t, s = rigid(src[keep], dst[keep], weights[keep])
        if s[1] < 0.0025:
            # A narrow/collinear patch is not a reliable rotation constraint.
            return None
        err = np.linalg.norm(src @ r.T + t - dst, axis=1)
        keep = err < radius
    if keep.sum() < required:
        return None
    return r, t, int(keep.sum()), float(np.median(err[keep]))


def optical_check(f):
    """Compare depth to observed feature Z on the actual depth image, not display UV."""
    if f.depth is None or f.features is None or len(f.features) < 12:
        return 1.0, 0, 0.0
    pts = f.features["xyz"][f.features["confidence"] >= 0.65]
    local = (pts - f.translation) @ f.rotation
    z = -local[:, 2]
    local = local[(z > 0.32) & (z < 6)]
    z = -local[:, 2]
    fx, fy, cx, cy = f.kd
    u = np.rint(local[:, 0] * fx / z + cx).astype(int)
    v = np.rint(-local[:, 1] * fy / z + cy).astype(int)
    h, w = f.depth.shape
    inside = (u > 0) & (v > 0) & (u < w - 1) & (v < h - 1)
    u, v, z = u[inside], v[inside], z[inside]
    if len(z) < 12:
        return 1.0, 0, 0.0
    # Avoid depth edges and foreground occlusion. Use median from a small cross.
    patch = (
        f.depth[v[:, None] + [0, 0, 0, -1, 1], u[:, None] + [0, -1, 1, 0, 0]].astype(
            "f"
        )
        * 0.001
    )
    valid = (patch > 0.2) & (patch < 8)
    patch[~valid] = np.inf
    d = np.sort(patch, axis=1)[:, 2]
    good = (
        np.isfinite(d)
        & valid[:, 0]
        & (np.abs(d - np.where(valid[:, 0], patch[:, 0], 0)) < 0.025 + 0.02 * z)
    )
    if f.confidence is not None:
        good &= f.confidence[v, u] >= 96
    ratio = z[good] / d[good]
    n = len(ratio)
    if n < 12:
        return 1.0, n, 0.0
    scale = float(np.median(ratio))
    deviation = float(np.median(np.abs(ratio - scale)))
    # Only use a coherent, small correction supported across the image.
    spread = np.std(u[good]) / w + np.std(v[good]) / h
    if n >= 20 and spread > 0.22 and deviation < 0.025 and 0.92 < scale < 1.08:
        return scale, n, abs(scale - 1)
    return 1.0, n, float(np.median(np.abs(ratio - 1)))


class Tracker:
    def __init__(self):
        self.anchor = None
        self.previous = None
        self.reference = None
        self.last_time = 0
        self.bank = {}
        self.cloud_time = 0
        self.correction = (IDENTITY, ZERO)
        self.scale = 1.0
        self.trail = deque(maxlen=240)
        self.rig = None
        self.integrated = 0
        self.rejected = 0
        self.recovery = None
        self.reacquired = False
        self.status = {"alignment": "none", "features": 0, "matches": 0, "reason": ""}

    def _hold(self, reason):
        self.rejected += 1
        self.status.update(alignment="hold", reason=reason)

    def _check_recovery(self, f):
        # Only consider repeated, mutually consistent local poses in the
        # same tracked AR world. A single jump must never move the crop.
        if not f.anchor_id or f.depth is None or not f.depth_time or not f.depth.any():
            self.recovery = None
            return False
        count = 1
        if self.recovery is not None:
            ts, pos, rotation, previous = self.recovery
            if f.depth_time <= ts:
                return False
            if (
                f.depth_time - ts <= 250_000_000
                and np.linalg.norm(f.translation - pos) < 0.08
                and rotation_angle(f.rotation @ rotation.T) < 8
            ):
                count = previous + 1
        self.recovery = (f.depth_time, f.translation.copy(), f.rotation.copy(), count)
        return count >= 4

    def align(self, f, *, live=False):
        if self.anchor is not None and self.anchor != f.anchor_id:
            raise ValueError("anchor changed: reset required")
        if f.time <= self.last_time:
            raise ValueError("stale pose")
        self.last_time = f.time
        self.anchor = f.anchor_id
        self.reacquired = False
        cloud = f.features if f.features is not None else np.empty(0, dtype=FEATURE)
        cloud = cloud[cloud["confidence"] >= 0.5]
        self.status = {
            "alignment": "anchor" if f.anchor_id else "legacy",
            "features": len(cloud),
            "matches": 0,
            "reason": "",
            "frame_version": 2 if f.anchor_id else 1,
            "focal_px": [round(float(val), 1) for val in f.kr[:2]],
            "depth_focal_px": [round(float(val), 1) for val in f.kd[:2]],
            "depth_age_ms": round(abs(f.time - f.depth_time) / 1e6, 2)
            if f.depth_time
            else None,
            "residual_mm": None,
            "depth_scale": 1.0,
            "depth_checks": 0,
        }
        if f.depth is not None:
            h, w = f.depth.shape
            fx, fy, cx, cy = f.kd
            if (
                fx < w * 0.12
                or fy < h * 0.12
                or not -0.25 * w < cx < 1.25 * w
                or not -0.25 * h < cy < 1.25 * h
            ):
                self.recovery = None
                return self._hold("深度内参异常")
        ids = cloud["id"].tolist()
        fresh = f.cloud_time > self.cloud_time
        retry = live and self._check_recovery(f)
        pairs = [] if retry else [i for i, k in enumerate(ids) if k in self.bank]
        r, t = self.correction
        src = cloud["xyz"]
        if len(pairs) >= 8 and fresh:
            dst = np.array([self.bank[ids[i]] for i in pairs], "f")
            fit = fit_tracks(src[pairs], dst, cloud["confidence"][pairs])
            if fit is not None:
                r, t, n, residual = fit
                self.status.update(
                    matches=n,
                    alignment="features",
                    residual_mm=round(residual * 1000, 2),
                )
                # Compare at the camera centre, not at a potentially distant world origin.
                if (
                    rotation_angle(r) > 8
                    or np.linalg.norm(r @ f.translation + t - f.translation) > 0.22
                ):
                    return self._hold("特征偏移过大，请返回已扫区域")
            elif np.median(np.linalg.norm(src[pairs] @ r.T + t - dst, axis=1)) > 0.085:
                return self._hold("特征不一致，请减慢移动")
        elif len(pairs) >= 8 and f.cloud_time == self.cloud_time:
            self.status["matches"] = len(pairs)
        updated = replace(f, translation=r @ f.translation + t, rotation=r @ f.rotation)
        prev = self.previous
        if prev is not None and not retry:
            elapsed = min(0.6, (f.time - prev.time) * 1e-9)
            shift = np.linalg.norm(updated.translation - prev.translation)
            turn = rotation_angle(updated.rotation @ prev.rotation.T)
            if shift > 0.12 + 3.0 * elapsed or turn > 12 + 270 * elapsed:
                return self._hold("位姿跳变，暂缓融合")
        scale, checks, discrepancy = optical_check(f)
        self.status.update(depth_checks=checks)
        if checks >= 24 and discrepancy > 0.25:
            self.recovery = None
            return self._hold("深度与特征距离冲突")
        if f.depth is not None:
            # Limit scale movement; a noisy set of newly visible features must
            # not move a wall from one frame to the next.
            self.scale += float(np.clip((scale - self.scale) * 0.18, -0.003, 0.003))
        if f.depth is not None and abs(self.scale - 1) > 0.001:
            depth = (
                np.rint(f.depth.astype("f") * self.scale).clip(0, 65535).astype("<u2")
            )
            updated = replace(updated, depth=depth)
            self.status["depth_scale"] = round(self.scale, 4)
        self.correction = (r, t)
        self.recovery = None
        if retry:
            self.reacquired = True
            self.bank.clear()
            self.trail.clear()
            self.rig = None
        if fresh:
            self.cloud_time = f.cloud_time
            corrected = src @ r.T + t
            for index, k in enumerate(ids):
                if k not in self.bank:
                    self.bank[k] = corrected[index].copy()
            if len(self.bank) > 32000:
                self.bank = dict(list(self.bank.items())[-24000:])
        self.update_rig(updated)
        self.previous = updated
        return updated

    def update_rig(self, f):
        pos = f.translation.copy()
        forward = -f.rotation[:, 2].copy()
        if self.rig is not None:
            dt = (f.time - self.previous.time) * 1e-9
            a = float(np.clip(1 - np.exp(-dt / 0.085), 0.12, 1))
            pos = self.rig["position"] * (1 - a) + pos * a
            forward = self.rig["forward"] * (1 - a) + forward * a
            length = np.linalg.norm(forward)
            forward = forward / length if length > 0.05 else -f.rotation[:, 2]
        # Keep a stable heading if the phone points straight down or up.
        if np.linalg.norm(forward[[0, 2]]) < 0.12:
            prior = self.rig["forward"][[0, 2]] if self.rig else np.array([0, -1], "f")
            forward = forward.copy()
            forward[[0, 2]] = 0.12 * prior / np.linalg.norm(prior)
            forward /= np.linalg.norm(forward)
        if not self.trail or np.linalg.norm(pos - self.trail[-1]) > 0.045:
            self.trail.append(pos)
        grid_y = self.rig["grid_y"] if self.rig else float(pos[1]) - 0.64
        self.rig = {
            "position": pos,
            "forward": forward,
            "trail": np.asarray(self.trail, "f"),
            "grid_y": grid_y,
        }

    def stabilize(self, frame, samples):
        """Constrain noisy depth to the last keyframe along the current camera ray."""
        ref = self.reference
        if len(samples) < 100:
            return samples
        if ref is None:
            self.reference = frame
            return samples
        delta = frame.translation - ref.translation
        distance = np.linalg.norm(delta)
        angle = rotation_angle(ref.rotation.T @ frame.rotation)
        if distance > 0.40 or angle > 32 or frame.time - ref.time > 1_500_000_000:
            self.reference = frame
            return samples

        if (
            distance > 0.12
            or angle > 10
            or frame.time - ref.time > 450_000_000
            or len(samples) > ref.depth.size * 0.8
            and ref.mode == "raw"
            and frame.mode != "raw"
        ):
            self.reference = frame
        count = native.constrain(ref, frame, samples)
        if count is not None:
            self.status["filtered"] = len(samples) - count
            return samples[:count]
        local = (samples[:, :3] - ref.translation) @ ref.rotation
        z = -local[:, 2]
        fx, fy, cx, cy = ref.kd
        h, w = ref.depth.shape
        u = np.rint(local[:, 0] * fx / np.maximum(0.10, z) + cx).astype(np.int32)
        v = np.rint(-local[:, 1] * fy / np.maximum(0.10, z) + cy).astype(np.int32)
        overlap = (z > 0.2) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
        u = u.clip(0, w - 1)
        v = v.clip(0, h - 1)
        prior = ref.depth[v, u].astype("f") * 0.001
        overlap &= (prior >= 0.2) & (prior <= 8)
        if ref.confidence is not None:
            overlap &= ref.confidence[v, u] >= 100
        diff = prior - z
        absolute = np.abs(diff)
        tolerance = 0.011 + 0.013 * prior
        consistent = overlap & (absolute < tolerance)
        # Snap by mixing *depth*, not translation, preserving the calibrated ray.
        # Reliable raw observations receive a smaller correction than smooth ones.
        gain = np.where(samples[:, 7] >= 0.63, 0.32, 0.68).astype("f")
        factor = np.where(
            consistent,
            diff * gain / np.maximum(0.10, z - delta @ (-ref.rotation[:, 2])),
            0,
        )
        samples[:, :3] += (samples[:, :3] - frame.translation) * factor[:, None]
        # Ignore small secondary sheets on already visible surfaces. Genuine
        # disocclusions (large depth steps) and high-confidence raw points survive.
        unstable = (
            overlap & ~consistent & (absolute < 3 * tolerance) & (samples[:, 7] < 0.63)
        )
        self.status["filtered"] = int(unstable.sum())
        return samples[~unstable] if unstable.any() else samples

    def metrics(self):
        return {**self.status, "integrated": self.integrated, "rejected": self.rejected}
