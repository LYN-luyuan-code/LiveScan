"""Cross-camera registration in the rear visual map. No independent front odometry."""

from dataclasses import replace

import cv2
import numpy as np

from .clean import SurfaceFilter
from .learned import learned_matches
from .tracking import rotation_angle
from .vision import (
    AXES,
    Key,
    camera_pose,
    constrain,
    descriptor,
    fit_scale,
    flow,
    lens_changed,
    match,
    preserve_landmarks,
    scale_lens,
    solve,
)


def exposure_pose(tracker, stamp):
    """Short signed interpolation/extrapolation, with explicit motion limits."""
    b, a = tracker.previous, tracker.prior_pose
    dt = stamp - b.time
    if dt == 0:
        return b.rotation, b.translation
    if (
        a is None
        or abs(dt) > 20_000_000
        or not 5_000_000 < b.time - a.time <= 350_000_000
    ):
        return None
    ratio = dt / (b.time - a.time)
    shift = (b.translation - a.translation) * ratio
    turn = cv2.Rodrigues(b.rotation @ a.rotation.T)[0] * ratio
    if np.linalg.norm(shift) > 0.018 or np.linalg.norm(turn) > np.radians(1.5):
        return None
    return cv2.Rodrigues(turn)[0] @ b.rotation, b.translation + shift


def agrees(a, b):
    return rotation_angle(a[0].T @ b[0]) < 1.3 and np.linalg.norm(a[1] - b[1]) < 0.035


def check_projection(key, result, pose, k):
    """Recheck inliers against the fixed rig, not the free PnP fit."""
    R, t, uv, xyz = result
    basis = pose[0] @ AXES
    r = basis.T @ key.rotation @ AXES
    shift = basis.T @ (key.translation - pose[1])
    projected = (xyz - t) @ R @ r.T + shift
    error = np.linalg.norm(
        projected[:, :2] / np.maximum(0.1, projected[:, 2:]) * k[:2] + k[2:] - uv,
        axis=1,
    )
    good = (projected[:, 2] > 0.2) & (error < 3)
    if good.sum() < 28 or np.median(error) > 1.8 or good.mean() < 0.75:
        return None
    return r, shift, uv[good], projected[good]


class DualCamera:
    def __init__(self):
        self.frames = 0
        self.filter = SurfaceFilter(gpu=False)
        self.reset()

    def reset(self, pair=None):
        self.pair = pair
        self.last = 0
        self.lock = None
        self.candidates = []
        self.key = None
        self.key_time = 0
        self.filter.reset()

    def begin(self, tracker, pair, front):
        status = tracker.status
        if pair != self.pair or tracker.reacquired:
            self.reset(pair)
        status.update(
            front_state="sync" if pair else "off",
            front_samples=0,
            front_frames=self.frames,
            front_skew_ms=None,
        )
        if pair is None or front is None or front.time <= self.last:
            return None
        self.last = front.time
        status.update(
            front_state="hold",
            front_skew_ms=round((front.time - tracker.last_time) / 1e6, 3),
        )
        return front

    def find_rear(self, tracker, rear, gray, k):
        # Across time, look only towards past views with a plausible opposite axis.
        candidates = sorted(
            (
                v
                for v in tracker.keys
                if v.rotation[:, 2] @ rear[0][:, 2] < -0.80
                and np.linalg.norm(v.translation - rear[1]) < 1.4
            ),
            key=lambda v: (
                v.rotation[:, 2] @ rear[0][:, 2]
                + 0.22 * np.linalg.norm(v.translation - rear[1])
            ),
        )
        if not candidates:
            return None
        features = descriptor(gray)
        for learned in (False, True):
            if learned:
                if not any(v.learned is not None for v in candidates[:3]):
                    break
                neural = tracker.extract_learned(gray)
                if neural is None:
                    break
            for key in candidates[: 3 if learned else 6]:
                if learned and key.learned is None:
                    continue
                pairs = (
                    learned_matches(key.learned, neural)
                    if learned
                    else match(key, features)
                )
                result = solve(key, pairs, k, gray.shape, learned=learned)
                if result is None or len(result[2]) < 32:
                    continue
                pose = camera_pose(key, result)
                if (
                    pose[0][:, 2] @ rear[0][:, 2] < -0.98
                    and np.linalg.norm(pose[1] - rear[1]) <= 0.18
                ):
                    return key, result, pose
        return None

    def calibrate(self, rear, pose, stamp):
        relative = (rear[0].T @ pose[0], rear[0].T @ (pose[1] - rear[1]))
        self.candidates = [
            c
            for c in self.candidates
            if stamp - c[2] < 2_000_000_000 and agrees(relative, c[0])
        ][-5:]
        self.candidates.append((relative, rear, stamp))
        if len(self.candidates) < 3 or not any(
            rotation_angle(r[0].T @ rear[0]) >= 2
            or np.linalg.norm(r[1] - rear[1]) >= 0.02
            for _, r, _ in self.candidates
        ):
            return
        # Project the mean back to SO(3), and keep one baseline for this stream.
        u, _, vt = np.linalg.svd(np.mean([c[0][0] for c in self.candidates], axis=0))
        if np.linalg.det(u @ vt) > 0:
            self.lock = u @ vt, np.median([c[0][1] for c in self.candidates], axis=0)
        self.candidates.clear()

    def measure(self, tracker, front):
        rear = exposure_pose(tracker, front.time)
        if rear is None or tracker.status["depth_partial"]:
            return None
        gray = cv2.cvtColor(front.rgb, cv2.COLOR_RGB2GRAY)
        if max(gray.shape) > 512:
            ratio = 512 / max(gray.shape)
            gray = cv2.resize(
                gray,
                tuple(round(a * ratio) for a in gray.shape[::-1]),
                interpolation=cv2.INTER_AREA,
            )
        k = scale_lens(front.kr, front.rgb.shape, gray.shape)
        if self.key is not None and lens_changed(self.key, k, gray.shape):
            self.reset(self.pair)
            self.last = front.time
        if gray.mean() < 20 or gray.std() < 4:
            return None
        gray = tracker.clahe.apply(cv2.GaussianBlur(gray, (3, 3), 0.6))
        corners = cv2.goodFeaturesToTrack(gray, 480, 0.012, 7, blockSize=5)
        if corners is None or len(corners) < 32:
            return None
        if self.lock is None:
            tracker.status["front_state"] = "calibrating"
        found = self.find_rear(tracker, rear, gray, k)
        if found is not None:
            key, result, pose = found
            if self.lock is None:
                self.calibrate(rear, pose, front.time)
        if self.lock is None:
            return None
        tracker.status["front_state"] = "hold"
        predicted = rear[0] @ self.lock[0], rear[1] + rear[0] @ self.lock[1]
        if found is None:
            if self.key is None or front.time - self.key_time > 450_000_000:
                return None
            key = self.key
            result = solve(key, flow(key, gray, k, predicted), k, gray.shape)
            if result is None or len(result[2]) < 35:
                return None
            pose = camera_pose(key, result)
        if not agrees(predicted, pose):
            return None
        verified = check_projection(key, result, predicted, k)
        if verified is None:
            return None
        try:
            depth = tracker.predict_depth(front.rgb, front.kr)
        except Exception:  # noqa: BLE001 - optional inference cannot interrupt the rear stream
            return None
        h, w = front.rgb.shape[:2]
        scale = min(tracker.raster_edge, max(depth.shape)) / max(h, w)
        z = cv2.resize(depth, (max(32, round(w * scale)), max(32, round(h * scale))))
        fit = fit_scale(z, verified, gray.shape, flexible=False)
        if fit is None or fit.error > min(0.10, 0.05 * np.median(verified[3][:, 2])):
            return None
        z = constrain(key, *verified[:2], k, gray.shape, fit.apply(z))
        valid = (z >= 0.2) & (z <= 8)
        if valid.sum() < 150:
            return None
        dense = cv2.resize(np.where(valid, z, 0), gray.shape[::-1])
        points, anchors = preserve_landmarks(corners, dense, k, *verified[2:])
        self.key = Key(
            gray,
            k,
            dense,
            *predicted,
            points,
            (None, None),
            anchors,
            group=tracker.group,
        )
        self.key_time = front.time
        return replace(
            front,
            depth=np.where(valid, np.rint(1000 * z), 0).astype("<u2"),
            confidence=np.where(valid, 128, 0).astype("u1"),
            kd=scale_lens(front.kr, front.rgb.shape, z.shape),
            rotation=predicted[0],
            translation=predicted[1],
            depth_time=front.time,
        )
