"""Simulated phone circles a panel. Verify both transmission and preview visibility."""

import asyncio
from io import BytesIO

import numpy as np
from PIL import Image

from backend.clean import selected
from backend.export import to_ply
from backend.protocol import ANCHOR, HEADER
from backend.server import Studio
from backend.visibility import decode, encode, facing
from tests.test_tracking import pose_y


def frame(seq, angle, color, depth=True):
    w, h = 112, 80
    t = (seq + 1) * 1_000_000_000
    k = (110, 110, 56, 40)
    rgb = BytesIO()
    Image.new("RGB", (w, h), color).save(rgb, "JPEG", quality=94)
    jpeg = rgb.getvalue()
    angle_rad = np.deg2rad(angle)
    position = (0.868 * np.sin(angle_rad), 0, 0.868 * np.cos(angle_rad) - 0.868)
    mm = np.full((h, w), 804, "<u2").tobytes() if depth else b""
    conf = bytes([220]) * w * h if depth else b""
    return (
        HEADER.pack(
            b"RGS2",
            seq,
            t,
            t,
            t if depth else 0,
            w,
            h,
            w if depth else 0,
            h if depth else 0,
            *k,
            *k,
            *position,
            *pose_y(angle),
            len(jpeg),
            len(mm),
            len(conf),
            2 if depth else 0,
        )
        + ANCHOR.pack(7, 0, 0, 0, 0, 0, 0, 0, 1, 0)
        + jpeg
        + mm
        + conf
    )


def middle(jpeg):
    return np.array(Image.open(BytesIO(jpeg)))[300:340, 460:500].mean(axis=(0, 1))


async def run():
    studio = Studio("synthetic")
    studio.source = "phone"
    pivot = (0, 0, -0.868, 1.45)
    front = (0, 0, 1.4, "orbit", pivot)
    back = (180, 0, 1.4, "orbit", pivot)
    try:
        clear = await studio.render(back)
        last, a = await studio.accept(frame(0, 0, (240, 84, 24)), 0)
        assert a["integrated"] == 1 and a["points"] > 5000
        before = to_ply(studio.cloud.data)
        red = await studio.render(front)
        assert middle(red)[0] > 200
        assert await studio.render(back) == clear
        assert await studio.render(front) == red
        assert before == to_ply(studio.cloud.data)
        assert (studio.data.observed != 0).all()
        # Orbiting changes only the virtual camera. A real motion supplies new faces.
        last, _ = await studio.accept(frame(1, 90, (0, 0, 0), False), last)
        for i in range(2, 6):
            last, a = await studio.accept(frame(i, 180, (24, 84, 240)), last)
            assert not a["rejected"]
        blue = await studio.render(back)
        assert middle(blue)[2] > 200 and middle(await studio.render(front))[0] > 200
        assert a["points"] > 10000 and studio.info()["observed_sides"]
        size, subset = selected(
            studio.cloud.data, (0, 0, -0.868, 0.22), 500, studio.cloud.observed
        )
        assert size > 500 and len(subset.observed) == len(subset) == 500
        assert ((subset[:, 2] + 0.868) * decode(subset.observed)[:, 2] > 0).all()
    finally:
        await studio.close()


def test_panel_visible_only_after_observation():
    asyncio.run(run())


def test_observation_codec_and_silhouette():
    rng = np.random.default_rng(881)
    rays = rng.normal(size=(18000, 3)).astype("f")
    rays /= np.linalg.norm(rays, axis=1)[:, None]
    assert np.min(np.sum(rays * decode(encode(rays)), axis=1)) > 0.9997
    assert encode([[0, 0, 0]])[0] == 0
    normal = np.tile([0, 0, 1], (5, 1))
    angles = np.radians([0, 80, 85, 90, 180]).astype("f")
    view = np.stack([np.sin(angles), np.zeros_like(angles), np.cos(angles)], axis=1)
    fade = facing(normal, view, encode(normal))
    np.testing.assert_allclose(fade, [1, 1, 0.5, 0, 0], atol=0.006)
