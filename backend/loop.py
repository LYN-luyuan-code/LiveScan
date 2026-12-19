"""Bounded recent-submap correction after a verified visual revisit."""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class LoopCorrection:
    first: int
    last: int
    pivot: np.ndarray
    offset: np.ndarray
    turn: np.ndarray

    @classmethod
    def between(cls, first, last, old_rotation, old_position, rotation, position):
        return cls(
            first,
            last,
            old_position.copy(),
            position - old_position,
            cv2.Rodrigues(rotation @ old_rotation.T)[0],
        )

    def transform(self, group):
        """Interpolate a rigid correction per keyframe, fixing the old anchor."""
        weight = (group - self.first) / (self.last - self.first)
        r = cv2.Rodrigues(self.turn * weight)[0].astype("f")
        t = self.pivot - r @ self.pivot + self.offset * weight
        return r, t
