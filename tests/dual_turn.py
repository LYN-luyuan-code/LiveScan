"""Synthetic inside-out turn. Known radial wall depth, no pose hints or injected keys."""

import asyncio
import base64
import struct
from collections import Counter

import cv2
import numpy as np

from backend.server import Studio
from backend.tracking import rotation_angle
from backend.vision import AXES
from tests.test_vision import rgb_packet


def yaw(angle):
    return cv2.Rodrigues(np.array([0, np.radians(angle), 0], "f"))[0]


class Cylinder:
    provider = "synthetic"

    def __init__(self):
        rng = np.random.default_rng(735)
        self.wall = cv2.GaussianBlur(
            rng.integers(0, 256, (400, 1536, 3), "u1"), (5, 5), 1.1
        )
        self.depths = []

    def frame(self, i, rotation, eye, focal):
        y, x = np.indices((192, 256), dtype="f")
        ray = (
            np.stack(((x - 128) / focal, (y - 96) / focal, np.ones_like(y)), 2)
            @ (rotation @ AXES).T
        )
        a = (ray[:, :, [0, 2]] ** 2).sum(2)
        b = ray[:, :, 0] * eye[0] + ray[:, :, 2] * eye[2]
        c = eye[0] ** 2 + eye[2] ** 2 - 4
        depth = ((np.sqrt(b * b - a * c) - b) / a).astype("f")
        self.depths.append(depth)
        xyz = eye + ray * depth[:, :, None]
        u = 1536 * np.arctan2(xyz[:, :, 0], xyz[:, :, 2]) / (2 * np.pi)
        v = 200 + 122 * xyz[:, :, 1]
        rgb = cv2.remap(self.wall, u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        return rgb_packet(i, rgb, focal)

    def infer(self, rgb, *, quality):
        return self.depths.pop(0)


async def turn():
    cv2.setNumThreads(4)
    model = Cylinder()
    studio = Studio("testing123", vision=model)
    try:
        studio.source = "phone"
        baseline = np.array([0.038, 0.007, 0.011], "f")
        relative = yaw(179.3)
        last = 0
        states = Counter()
        errors = []
        for i in range(82):
            angle = i * 3
            model.depths.clear()
            rear = model.frame(i, yaw(angle), np.zeros(3, "f"), 215)
            # 8 ms shutter offset at 60°/s.
            b = yaw(angle + 0.48)
            front = bytearray(model.frame(i, b @ relative, b @ baseline, 226))
            stamp = 1_000_000_000 + 50_000_000 * i
            struct.pack_into("<Q", front, 8, stamp + 8_000_000)
            msg = {
                "type": "capture",
                "seq": i,
                "time_ns": stamp,
                "pair": 12,
                "accel": [0, -9.81, 0],
                "imu_time_ns": stamp,
                "front": base64.b64encode(front).decode(),
            }
            last, ack = await studio.accept(rear, last, capture=msg)
            states[ack["front_state"]] += 1
            if ack["front_samples"]:
                key = studio.dual.key
                errors.append(
                    [
                        np.linalg.norm(key.translation - b @ baseline) * 1000,
                        rotation_angle(key.rotation.T @ b @ relative),
                    ]
                )
        xyz = studio.cloud.data[:, :3]
        radial = np.abs(np.linalg.norm(xyz[:, [0, 2]], axis=1) - 2) * 1000
        print(
            "synthetic known depth",
            dict(states),
            "median/p95 radial mm",
            np.percentile(radial, [50, 95]),
            "paired archive",
            sum(v.paired for v in studio.archive.views),
        )
        assert len(errors) >= 8, (states, studio.tracker.status)
        print(
            "median/p95 front position mm and rotation deg",
            np.percentile(errors, [50, 95], axis=0),
        )
        assert np.percentile(radial, 95) < 35 and np.median(errors, axis=0)[0] < 35
        assert any(v.paired for v in studio.archive.views)
        assert not studio.removed
    finally:
        await studio.close()


if __name__ == "__main__":
    asyncio.run(turn())
