"""Reconstruction resolution and processing budgets, independent of preview size."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    voxel: float
    samples: int
    capacity: int
    live_capacity: int
    history: int = 0
    warmup: int = 0


PROFILES = {
    "fast": Profile(0.012, 38_400, 2_000_000, 240_000),
    "balanced": Profile(0.008, 76_800, 2_000_000, 320_000),
    "high": Profile(0.005, 115_200, 3_000_000, 360_000, 5),
    "ultra": Profile(0.003, 153_600, 4_000_000, 400_000, 8, 5),
}
