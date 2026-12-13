"""Per-viewer controls. A camera pivot is never part of the map transform."""

import asyncio
import math

from . import orbit

DEFAULT = (0.0, 0.0, 1.4)


def pair(obj, key, low=0.0, high=1.0):
    if key not in obj:
        return None
    value = obj[key]
    if (
        not isinstance(value, list)
        or len(value) != 2
        or any(type(v) not in (int, float) or not low <= v <= high for v in value)
    ):
        raise ValueError("bad " + key)
    return tuple(map(float, value))


class Camera:
    def __init__(self):
        self.mode = "follow"
        self.pose = self.orbit_pose = DEFAULT
        self.epoch = None
        self.pivot = None
        self.last_image = None

    def view(self, epoch, data):
        if self.epoch != epoch:
            self.epoch = epoch
            self.pivot = None
            self.last_image = None
        if self.mode == "follow":
            return (*self.pose, "follow")
        if self.pivot is None and len(data):
            self.pivot = orbit.fit(data)
        return (*self.pose, "orbit", self.pivot)

    def presented(self, epoch, data, view):
        # Hit-test the surfaces that reached this viewer, not a subsequent scan.
        if self.epoch == epoch and self.mode == "orbit" and view[3] == "orbit":
            self.last_image = (data, view)

    async def change(self, obj, epoch, data):
        if not isinstance(obj, dict) or obj.get("type") != "view":
            raise ValueError
        yaw, pitch, zoom = pose = tuple(float(obj[k]) for k in ("yaw", "pitch", "zoom"))
        mode = obj.get("camera", "follow")
        if (
            mode not in ("follow", "orbit")
            or not all(map(math.isfinite, pose))
            or abs(pitch) > 89
            or not 0.2 <= zoom <= 6
            or type(obj.get("fit", False)) is not bool
        ):
            raise ValueError
        pose = ((yaw + 180) % 360 - 180, pitch, zoom)
        pan = pair(obj, "pan", -2.0, 2.0)
        cursor = pair(obj, "cursor")
        focus = pair(obj, "focus")
        if mode == "orbit":
            self.view(epoch, data)
            pivot = self.pivot
            if obj.get("fit") or pivot is None:
                pivot = orbit.fit(data) if len(data) else None
            elif focus is not None and self.last_image is not None:
                visible, view = self.last_image
                if view[4] is not None:
                    pivot = await asyncio.to_thread(
                        orbit.adjust, visible, view[4], view[:3], view[:3], focus=focus
                    )
                    if self.epoch != epoch:
                        return
            elif pan is not None or cursor is not None:
                pivot = orbit.adjust(
                    data, pivot, self.orbit_pose, pose, pan=pan, cursor=cursor
                )
            self.orbit_pose = pose
            self.pivot = pivot
        else:
            self.last_image = None
        self.pose = pose
        self.mode = mode
