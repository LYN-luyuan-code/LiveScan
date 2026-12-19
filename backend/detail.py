"""Bounded in-memory keyframe archive and immutable post-scan result."""

from dataclasses import replace

import cv2
import numpy as np

from .pose_graph import View
from .surface import limit_depth
from .tracking import rotation_angle
from .visibility import Preview


class Archive:
    def __init__(self):
        self.views = []

    def correct(self, correction):
        for v in self.views:
            if correction.first < v.group <= correction.last:
                r, t = correction.transform(v.group)
                v.rotation = r @ v.rotation
                v.translation = r @ v.translation + t

    def record(self, tracker, frame, far, region=None):
        key = tracker.recent
        if tracker.status.get("depth_partial"):
            return
        if self.views:
            last = self.views[-2] if self.views[-1].paired else self.views[-1]
            distance = np.linalg.norm(key.translation - last.translation)
            turn = rotation_angle(last.rotation.T @ key.rotation)
            # A little overlap at close range helps preserve small details.
            if distance < 0.08 and turn < 9:
                return
        self._store(key, frame, far, region, False)

    def record_front(self, key, frame, rear_stamp, far, region):
        if (
            self.views
            and not self.views[-1].paired
            and self.views[-1].stamp == rear_stamp
        ):
            self._store(key, frame, far, region, True)

    def _store(self, key, frame, far, region, paired):
        rgb = frame.rgb
        if max(rgb.shape[:2]) > 800:
            factor = 800 / max(rgb.shape[:2])
            rgb = cv2.resize(
                rgb,
                tuple(round(d * factor) for d in rgb.shape[:2][::-1]),
                interpolation=cv2.INTER_AREA,
            )
        z = (
            cv2.resize(
                frame.depth, key.gray.shape[::-1], interpolation=cv2.INTER_NEAREST_EXACT
            ).astype("f")
            * 0.001
        )
        if np.count_nonzero((z > 0.2) & (z <= far)) < 0.05 * z.size:
            return
        self.views.append(
            View(
                key.gray,
                key.k,
                z,
                key.rotation,
                key.translation,
                rgb,
                far,
                key.group,
                frame.time,
                paired=paired,
            )
        )
        if region:
            v = self.views[-1]
            v.mask = limit_depth(v, region) > 0
        if len(self.views) > 128:
            # Preserve both endpoints. Thin the smallest angular/spatial gap.
            primary = [i for i, v in enumerate(self.views) if not v.paired]
            p = np.stack([self.views[i].translation for i in primary])
            axis = np.stack([self.views[i].rotation[:, 2] for i in primary])
            costs = np.linalg.norm(p[2:] - p[:-2], axis=1) + 0.65 * np.linalg.norm(
                axis[2:] - axis[:-2], axis=1
            )
            i = primary[int(np.argmin(costs)) + 1]
            del self.views[i : i + (2 if self.views[i + 1].paired else 1)]

    def snapshot(self):
        return [replace(v) for v in self.views]


def preview(mesh, views, rig):
    points = mesh.vertices[:: max(1, (len(mesh.vertices) + 79999) // 80000), :3]
    data = np.zeros((len(points), 11), "f").view(Preview)
    data[:, :3] = points
    data.mesh = mesh
    data.flags.writeable = False
    views = [v for v in views if not v.paired]
    last = views[-1]
    return data, {
        **rig,
        "position": last.translation,
        "forward": -last.rotation[:, 2],
        "trail": np.stack([v.translation for v in views[-40:]]),
    }
